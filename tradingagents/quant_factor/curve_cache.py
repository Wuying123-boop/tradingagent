"""供量化因子分析师使用的简化策略曲线统计。

对 Adaptive Rotation 策略在最近窗口上做每周调仓的回放：每周都全新运行
引擎（周与周之间不携带仓位或止损状态），得到的权重套用到下一周的收益上，
现金收益为 0%。结果以 JSON 缓存，在其计算所用交易日所属的
自然周内有效。

任何失败都降级为 ``None``——曲线只是辅助证据，绝不值得为其阻断一次分析。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from pathlib import Path

import pandas as pd

from .engine_adapter import (
    align_weekly,
    fetch_weekly_price_data,
    import_engine_class,
    isolated_config_path,
    load_rotation_yaml,
    required_market_symbols,
    resolve_cache_dir,
    resolve_quant_factor_config,
    rotation_universe,
)
from .schemas import CurveStats

logger = logging.getLogger(__name__)

_CACHE_FILE = "curve_stats.json"


def _cache_fingerprint(rotation_yaml: dict, cfg: dict) -> str:
    """标识一条缓存条目所属的策略配置 + 回放设置。"""
    payload = {
        "rotation": rotation_yaml,
        "curve_lookback_years": cfg["curve_lookback_years"],
        "history_years": cfg["history_years"],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]


def _week_key(trade_date: str) -> str:
    """交易日所属的自然周，例如 ``2026-W45``。"""
    iso = pd.Timestamp(trade_date).isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _read_cache(cache_path: Path, trade_date: str, fingerprint: str) -> CurveStats | None:
    try:
        entries = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    entry = entries.get(_week_key(trade_date))
    if not entry or entry.get("fingerprint") != fingerprint:
        return None
    try:
        return CurveStats.model_validate(entry["stats"])
    except (KeyError, ValueError):
        return None


def _write_cache(cache_path: Path, trade_date: str, fingerprint: str, stats: CurveStats) -> None:
    try:
        entries = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        entries = {}
    entries[_week_key(trade_date)] = {
        "fingerprint": fingerprint,
        "stats": stats.model_dump(),
    }
    try:
        cache_path.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("could not write quant factor curve cache: %s", exc)


def _portfolio_returns(
    engine_cls,
    config_path: Path,
    weekly: dict[str, pd.Series],
    rebalance_dates: pd.DatetimeIndex,
) -> list[float]:
    """每周组合收益：每周新建引擎，权重持有一周。"""
    returns: list[float] = []
    for start, end in zip(rebalance_dates[:-1], rebalance_dates[1:], strict=True):
        engine = engine_cls(config_path=str(config_path))
        weights, _audit = engine.run(price_data=weekly, as_of_date=start, mode="backtest")
        period_return = 0.0
        for symbol, weight in weights.weights.items():
            series = weekly.get(symbol)
            if series is None or weight == 0:
                continue
            p0, p1 = series.get(start), series.get(end)
            if p0 is None or p1 is None or pd.isna(p0) or pd.isna(p1) or p0 == 0:
                continue
            symbol_return = weight * (float(p1) / float(p0) - 1.0)
            if math.isfinite(symbol_return):
                period_return += symbol_return
        returns.append(period_return)
    return returns


def _summarize(returns: list[float], trade_date: str, window_start: pd.Timestamp) -> CurveStats | None:
    if len(returns) < 8:
        return None
    nav = pd.Series(returns, dtype=float).add(1.0).cumprod()

    def trailing(weeks: int) -> float | None:
        if len(returns) < weeks:
            return None
        return float(pd.Series(returns[-weeks:]).add(1.0).prod() - 1.0)

    series = pd.Series(returns, dtype=float)
    std = series.std(ddof=1)
    sharpe = None
    if std and not pd.isna(std) and std > 0:
        sharpe = float(series.mean() / std * math.sqrt(52))

    running_max = nav.cummax()
    drawdowns = nav / running_max - 1.0
    return CurveStats(
        as_of_date=str(trade_date),
        window_start=window_start.strftime("%Y-%m-%d"),
        weeks=len(returns),
        ret_4w=trailing(4),
        ret_12w=trailing(12),
        ret_26w=trailing(26),
        sharpe_annualized=sharpe,
        max_drawdown=float(drawdowns.min()),
        current_drawdown=float(drawdowns.iloc[-1]),
    )


def _compute_curve_stats(trade_date: str, cfg: dict, cache_dir: Path) -> CurveStats | None:
    rotation_yaml = load_rotation_yaml(cfg)
    symbols, _mapping = rotation_universe(rotation_yaml)
    lookback_years = int(cfg["curve_lookback_years"])
    weekly = align_weekly(
        fetch_weekly_price_data(
            symbols, trade_date, max(lookback_years, int(cfg["history_years"])),
            required=required_market_symbols(rotation_yaml),
        )
    )
    trade_ts = pd.Timestamp(trade_date).normalize()
    window_start = trade_ts - pd.DateOffset(years=lookback_years)
    all_dates = next(iter(weekly.values())).index
    rebalance_dates = all_dates[(all_dates >= window_start) & (all_dates <= trade_ts)]
    if len(rebalance_dates) < 10:
        return None
    engine_cls = import_engine_class(cfg)
    config_path = isolated_config_path(rotation_yaml, cache_dir)
    returns = _portfolio_returns(engine_cls, config_path, weekly, rebalance_dates)
    return _summarize(returns, trade_date, rebalance_dates[0])


def get_strategy_curve_stats(trade_date: str, cfg: dict | None = None) -> CurveStats | None:
    """在自然周匹配时从缓存取策略曲线统计，否则现算。

    任何失败都返回 None；调用方在报告中注明该缺口后继续。
    """
    cfg = resolve_quant_factor_config(cfg)
    try:
        cache_dir = resolve_cache_dir(cfg)
        cache_path = cache_dir / _CACHE_FILE
        fingerprint = _cache_fingerprint(load_rotation_yaml(cfg), cfg)
        cached = _read_cache(cache_path, trade_date, fingerprint)
        if cached is not None:
            return cached
        stats = _compute_curve_stats(trade_date, cfg, cache_dir)
    except Exception as exc:
        logger.warning("quant factor curve stats unavailable: %s", exc)
        return None
    if stats is not None:
        _write_cache(cache_path, trade_date, fingerprint, stats)
    return stats
