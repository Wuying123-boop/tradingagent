"""量化因子分析师使用的策略曲线统计。

对 Adaptive Rotation 策略在最近窗口上做每周调仓的回放/回测：每周用内置
引擎算出目标权重，再交给所选引擎计算组合曲线。

- ``internal``：原有口径，按周收益加权，现金 0%、无成本；
- ``akquant``：安装了 AKQuant 时启用，用同一套权重做事件驱动回测，
  支持佣金、滑点、成交限制与拒单；失败会自动降级回内部回放。

结果以 JSON 缓存，在其计算所用交易日所属的自然周内有效；缓存指纹包含
引擎与成本参数，切换引擎不会复用旧结果。
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import pandas as pd

from .backtest import (
    ENGINE_AKQUANT,
    akquant_curve_stats,
    internal_curve_stats,
    resolve_backtest_engine,
    restrict_schedule,
)
from .engine_adapter import (
    align_weekly,
    fetch_weekly_ohlcv,
    fetch_weekly_price_data,
    import_engine_class,
    isolated_config_path,
    load_rotation_yaml,
    required_market_symbols,
    resolve_cache_dir,
    resolve_quant_factor_config,
    rotation_universe,
    tradeable_symbols,
)
from .schemas import CurveStats

logger = logging.getLogger(__name__)

_CACHE_FILE = "curve_stats.json"


def _cache_fingerprint(rotation_yaml: dict, cfg: dict) -> str:
    """标识一条缓存条目所属的策略配置 + 回放设置 + 回测引擎。"""
    payload = {
        "rotation": rotation_yaml,
        "curve_lookback_years": cfg["curve_lookback_years"],
        "history_years": cfg["history_years"],
        "backtest_engine": cfg.get("backtest_engine"),
        "resolved_backtest_engine": resolve_backtest_engine(cfg),
        "backtest_initial_cash": cfg.get("backtest_initial_cash"),
        "backtest_commission_rate": cfg.get("backtest_commission_rate"),
        "backtest_slippage": cfg.get("backtest_slippage"),
        "backtest_timezone": cfg.get("backtest_timezone"),
        "backtest_days_per_year": cfg.get("backtest_days_per_year"),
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


def _weight_schedule(
    engine_cls,
    config_path: Path,
    weekly: dict[str, pd.Series],
    rebalance_dates: pd.DatetimeIndex,
) -> dict[pd.Timestamp, dict[str, float]]:
    """每个调仓周的目标权重：每周新建引擎，避免仓位/止损状态跨周延续。"""
    schedule: dict[pd.Timestamp, dict[str, float]] = {}
    for start in rebalance_dates:
        engine = engine_cls(config_path=str(config_path))
        weights, _audit = engine.run(
            price_data=weekly,
            as_of_date=pd.Timestamp(start).strftime("%Y-%m-%d"),
            mode="backtest",
        )
        schedule[pd.Timestamp(start)] = {
            symbol: float(weight)
            for symbol, weight in weights.weights.items()
            if float(weight) > 1e-9
        }
    return schedule


def _compute_curve_stats(trade_date: str, cfg: dict, cache_dir: Path) -> CurveStats | None:
    rotation_yaml = load_rotation_yaml(cfg)
    symbols, _mapping = rotation_universe(rotation_yaml)
    lookback_years = int(cfg["curve_lookback_years"])
    history_years = max(lookback_years, int(cfg["history_years"]))
    weekly = align_weekly(
        fetch_weekly_price_data(
            symbols,
            trade_date,
            history_years,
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
    schedule = _weight_schedule(engine_cls, config_path, weekly, rebalance_dates)

    engine = resolve_backtest_engine(cfg)
    if engine == ENGINE_AKQUANT:
        try:
            ohlcv = fetch_weekly_ohlcv(
                tradeable_symbols(rotation_yaml),
                trade_date,
                history_years,
            )
            restricted, dropped = restrict_schedule(schedule, set(ohlcv))
            if dropped:
                logger.info(
                    "quant backtest: %d symbol(s) without weekly OHLCV are treated as cash: %s",
                    len(dropped),
                    dropped,
                )
            stats = akquant_curve_stats(ohlcv, restricted, cfg, trade_date)
            if stats is not None:
                return stats
            logger.warning("AKQuant produced no curve stats; using the internal replay")
        except Exception as exc:
            logger.warning(
                "AKQuant backtest failed (%s: %s); using the internal replay",
                type(exc).__name__,
                exc,
            )
    return internal_curve_stats(weekly, schedule, trade_date)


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
