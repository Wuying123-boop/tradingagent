"""从 TradingAgents 到 FinRL-Trading Adaptive Rotation 引擎的桥接。

引擎位于兄弟仓库，惰性导入：只有真正请求量化因子计算时才把 FinRL
项目根目录放进 ``sys.path``，因此其他每次运行都不为这层集成付出任何代价。

数据始终来自 TradingAgents 数据层（``load_ohlcv``，yfinance 供应商），
截断到交易日——绝不使用 FinRL 项目自带的数据流水线。引擎的磁盘输出
通过向它提供改写过的 YAML 配置副本而重定向到 TA 缓存，因此运行
永远不会写入 FinRL 检出目录。
"""

from __future__ import annotations

import copy
import importlib
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path

import pandas as pd
import yaml

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.vendors.yahoo.ohlcv import load_ohlcv
from tradingagents.default_config import QUANT_FACTOR_DEFAULTS

from .schemas import QuantFactorResult

logger = logging.getLogger(__name__)

_ENGINE_MODULE = "src.strategies.adaptive_rotation.adaptive_rotation_engine"

# 引擎的市场状态检测离不开这些序列。
_REQUIRED_MARKET_SYMBOLS = ("^GSPC", "^VIX")


class QuantFactorError(Exception):
    """量化因子无法计算；分析师降级为仅输出缺失标记。"""


def resolve_quant_factor_config(cfg: dict | None) -> dict:
    """返回补齐了缺失键默认值的 ``quant_factor`` 配置节。"""
    return {**QUANT_FACTOR_DEFAULTS, **(cfg or {})}


def resolve_cache_dir(cfg: dict) -> Path:
    """适配器存放改写后配置、引擎输出与曲线缓存的位置。"""
    cache_dir = cfg.get("cache_dir")
    if not cache_dir:
        cache_dir = os.path.join(get_config()["data_cache_dir"], "quant_factor")
    path = Path(cache_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def import_engine_class(cfg: dict):
    """从配置的 FinRL 检出目录导入 ``AdaptiveRotationEngine``。

    检出目录不存在或其依赖未安装时，抛出带可操作提示的 QuantFactorError。
    """
    project_path = Path(cfg["finrl_project_path"])
    if not project_path.is_dir():
        raise QuantFactorError(
            f"FinRL project path does not exist: {project_path}. Set "
            "quant_factor.finrl_project_path (or TRADINGAGENTS_QUANT_FACTOR_FINRL_PATH) "
            "to the FinRL-Trading repository root."
        )
    root = str(project_path)
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        module = importlib.import_module(_ENGINE_MODULE)
    except ImportError as exc:
        raise QuantFactorError(
            f"could not import the FinRL adaptive rotation engine from {root}: {exc}. "
            "Install the FinRL project's dependencies into this environment (e.g. "
            "`pip install -e <finrl>` or at least `pip install pandas_market_calendars "
            "pyyaml pydantic`)."
        ) from exc
    return module.AdaptiveRotationEngine


def load_rotation_yaml(cfg: dict) -> dict:
    """轮换策略的 YAML 配置，以普通 dict 形式返回（路径不做改动）。"""
    config_path = Path(cfg["finrl_rotation_config"])
    if not config_path.is_absolute():
        config_path = Path(cfg["finrl_project_path"]) / config_path
    if not config_path.is_file():
        raise QuantFactorError(f"rotation config not found: {config_path}")
    try:
        with open(config_path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        raise QuantFactorError(f"failed to parse rotation config {config_path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("asset_groups"), dict):
        raise QuantFactorError(f"rotation config {config_path} has no asset_groups section")
    return data


def rotation_universe(rotation_yaml: dict) -> tuple[list[str], dict[str, str]]:
    """引擎需要的全部 symbol，以及 symbol → 资产分组的映射。"""
    symbol_to_group: dict[str, str] = {}
    for group_name, group in rotation_yaml.get("asset_groups", {}).items():
        for symbol in group.get("symbols", []) or []:
            symbol_to_group.setdefault(symbol, group_name)
    symbols = set(symbol_to_group)
    symbols.update(required_market_symbols(rotation_yaml))
    return sorted(symbols), symbol_to_group


def required_market_symbols(rotation_yaml: dict) -> tuple[str, ...]:
    """市场状态检测离不开的序列：基准 + ^GSPC + ^VIX。"""
    benchmark = (rotation_yaml.get("benchmark") or {}).get("excess_return_benchmark") or "QQQ"
    return (benchmark, *_REQUIRED_MARKET_SYMBOLS)


def _daily_to_weekly(close: pd.Series) -> pd.Series:
    """把日收盘价聚合为周 K 线，以该周最后一个交易日标注。

    用实际最后交易日（而非日历上的周五）标注，使每根 K 线的标签都不晚于
    交易日，于是周中的分析仍能看到当前尚未走完的一周，
    而不会出现任何日期超前的行。
    """
    grouped = close.groupby(close.index.to_period("W-FRI"))
    weekly = grouped.last().dropna()
    weekly.index = pd.DatetimeIndex(grouped.apply(lambda s: s.index[-1]).values)
    return weekly


def fetch_weekly_price_data(
    symbols: list[str],
    trade_date: str,
    history_years: int,
    required: tuple[str, ...] = (),
) -> dict[str, pd.Series]:
    """每个 symbol 的周收盘序列，取自 TA 数据层，不晚于 trade_date。

    可交易 symbol 加载失败会记警告并丢弃（引擎容忍不完整的股票池）；
    ``required`` 的 symbol 失败则中止计算，因为没有它市场状态检测
    会静默退化。
    """
    trade_ts = pd.Timestamp(trade_date).normalize()
    start_ts = trade_ts - pd.DateOffset(years=history_years)
    weekly: dict[str, pd.Series] = {}
    for symbol in symbols:
        try:
            frame = load_ohlcv(symbol, as_of_date=trade_date)
        except Exception as exc:
            if symbol in required:
                raise QuantFactorError(
                    f"no usable OHLCV for required symbol {symbol} as of {trade_date}: {exc}"
                ) from exc
            logger.warning("dropping %s from the rotation universe: %s", symbol, exc)
            continue
        close = frame.set_index("Date")["Close"].sort_index()
        # 双重保险：load_ohlcv 已按 as_of_date 过滤，但即便底层供应商
        # 发生变化，引擎也绝不能看到晚于交易日的行。
        close = close[(close.index >= start_ts) & (close.index <= trade_ts)]
        if close.empty:
            if symbol in required:
                raise QuantFactorError(
                    f"no price history for {symbol} in the {history_years}y window"
                )
            logger.warning("dropping %s: no price history in the window", symbol)
            continue
        weekly[symbol] = _daily_to_weekly(close)
    return align_weekly(weekly)


def align_weekly(weekly: dict[str, pd.Series]) -> dict[str, pd.Series]:
    """把所有序列对齐到各周日期并集，空档用前值填充。

    复刻 FinRL 预处理器中的 ``align_symbols_to_common_dates``，
    前向填充最多只跨两个连续空档。
    """
    all_dates = pd.DatetimeIndex([])
    for series in weekly.values():
        all_dates = all_dates.union(series.index)
    all_dates = all_dates.sort_values()
    return {symbol: series.reindex(all_dates).ffill(limit=2) for symbol, series in weekly.items()}


def isolated_config_path(rotation_yaml: dict, cache_dir: Path) -> Path:
    """写出一份输出路径全部指向 TA 缓存的轮换 YAML 副本。

    引擎收到的是这份改写后的副本，因此它持久化的任何 state/audit/weights
    文件都落在 TA 缓存目录下，而不是 FinRL 检出目录。
    仅当内容变化时才重写该文件。
    """
    isolated = copy.deepcopy(rotation_yaml)
    output_root = cache_dir / "finrl_output"
    paths = isolated.setdefault("paths", {})
    paths["output_root"] = str(output_root)
    paths["state_dir"] = str(output_root / "state" / "adaptive_rotation")
    paths["audit_dir"] = str(output_root / "audit" / "adaptive_rotation")
    paths["weights_dir"] = str(output_root / "weights" / "adaptive_rotation")
    # 适配器在内存中供价格，从不读 FinRL 的 CSV 存储；
    # 把 data_root 指向缓存内目录，使任何路径都不会解析进
    # FinRL 目录树。
    paths["data_root"] = str(output_root / "data")
    target = cache_dir / "adaptive_rotation_ta.yaml"
    rendered = yaml.safe_dump(isolated, default_flow_style=False, sort_keys=False)
    if not target.exists() or target.read_text(encoding="utf-8") != rendered:
        target.write_text(rendered, encoding="utf-8")
    return target


def _run_engine(engine_cls, config_path: Path, price_data: dict, trade_date: str, timeout: float):
    """针对一个决策日期的一次引擎运行，可选限时。"""

    def job():
        engine = engine_cls(config_path=str(config_path))
        return engine.run(price_data=price_data, as_of_date=trade_date, mode="backtest")

    if not timeout or timeout <= 0:
        return job()
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(job)
    try:
        return future.result(timeout=timeout)
    except FuturesTimeoutError:
        raise QuantFactorError(f"engine run exceeded the {timeout:.0f}s timeout") from None
    finally:
        # 绝不在卡住的引擎线程上阻塞流水线。
        executor.shutdown(wait=False)


def _extract_result(
    ticker: str,
    trade_date: str,
    weights,
    audit_log,
    symbol_to_group: dict[str, str],
) -> QuantFactorResult:
    group = symbol_to_group.get(ticker)
    group_strength = audit_log.group_strength or {}
    metrics = group_strength.get("metrics") or {}
    group_metrics = metrics.get(group) if group else None
    ranking = (audit_log.asset_ranking or {}).get(group) if group else None
    scores = (ranking or {}).get("scores") or {}
    score = scores.get(ticker)
    effective = (audit_log.regime or {}).get("effective") or {}
    exception_symbols = list(getattr(weights, "exception_symbols", None) or [])
    return QuantFactorResult(
        ticker=ticker,
        trade_date=str(trade_date),
        in_universe=group is not None,
        target_weight=float(weights.weights.get(ticker, 0.0)),
        asset_group=group,
        group_active=bool(group and group in (weights.active_groups or [])),
        group_rank=group_metrics.get("rank") if group_metrics else None,
        group_count=len(metrics),
        group_excess_return=(
            float(group_metrics["excess_return"])
            if group_metrics and group_metrics.get("excess_return") is not None
            else None
        ),
        zscore=float(score["zscore"]) if score and score.get("zscore") is not None else None,
        rank_in_group=score.get("rank") if score else None,
        group_size=len(scores),
        regime_state=str(weights.regime_state),
        group_cap=float(effective.get("group_cap", 0.0) or 0.0),
        cash_floor=float(effective.get("cash_floor", 0.0) or 0.0),
        cash_weight=float(weights.cash_weight),
        invested_weight=float(weights.get_invested_weight()),
        exception_asset=ticker in exception_symbols,
    )


def compute_quant_factor(ticker: str, trade_date: str, cfg: dict | None = None) -> QuantFactorResult:
    """截至 trade_date，ticker 在 Adaptive Rotation 策略中的位置。

    确定性：价格来自截断到 trade_date 的 TA 数据层，全部数字来自 FinRL
    引擎运行。任何失败都抛出 QuantFactorError；分析师节点会把它变成
    缺失报告的标记，而不是中止整次运行。
    """
    cfg = resolve_quant_factor_config(cfg)
    try:
        rotation_yaml = load_rotation_yaml(cfg)
        symbols, symbol_to_group = rotation_universe(rotation_yaml)
        weekly = fetch_weekly_price_data(
            symbols, trade_date, int(cfg["history_years"]),
            required=required_market_symbols(rotation_yaml),
        )
        cache_dir = resolve_cache_dir(cfg)
        config_path = isolated_config_path(rotation_yaml, cache_dir)
        engine_cls = import_engine_class(cfg)
        weights, audit_log = _run_engine(
            engine_cls, config_path, weekly, trade_date, float(cfg["compute_timeout_seconds"])
        )
    except QuantFactorError:
        raise
    except Exception as exc:
        raise QuantFactorError(f"{type(exc).__name__}: {exc}") from exc
    return _extract_result(ticker, trade_date, weights, audit_log, symbol_to_group)
