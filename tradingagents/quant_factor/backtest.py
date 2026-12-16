"""量化策略曲线的两种计算引擎：内部每周回放与可选的 AKQuant 回测。

内部回放（``internal``）沿用原有口径：每周按目标权重持有到下一周，
现金收益 0%，不考虑交易成本。它与因子引擎完全同源，永远可用。

AKQuant（``akquant``）把同一套周度权重交给事件驱动回测：支持真实佣金、
滑点、成交限制与拒单，产出更可信的曲线统计。只有安装了 ``akquant``
且版本在支持范围内时才会启用；任何失败都会降级回内部回放。
"""

from __future__ import annotations

import logging
import math
from typing import Any

import pandas as pd

from .schemas import CurveStats

logger = logging.getLogger(__name__)

ENGINE_AUTO = "auto"
ENGINE_AKQUANT = "akquant"
ENGINE_INTERNAL = "internal"

_AKQUANT_MIN = (0, 4, 20)
_AKQUANT_MAX = (0, 5)
_MIN_WEEKS = 9  # 至少 8 个周收益，避免统计噪声


def _version_tuple(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(text or "0").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _akquant_version() -> tuple[int, ...] | None:
    try:
        import akquant
    except Exception:
        return None
    return _version_tuple(getattr(akquant, "__version__", "0"))


def resolve_backtest_engine(cfg: dict) -> str:
    """按配置选择引擎；不可用时回退到内部回放。"""
    requested = str(cfg.get("backtest_engine") or ENGINE_AUTO).strip().lower()
    if requested not in (ENGINE_AUTO, ENGINE_AKQUANT, ENGINE_INTERNAL):
        requested = ENGINE_AUTO
    if requested == ENGINE_INTERNAL:
        return ENGINE_INTERNAL
    version = _akquant_version()
    if version is None:
        if requested == ENGINE_AKQUANT:
            logger.warning(
                "quant backtest engine 'akquant' requested but not installed; "
                "falling back to the internal replay"
            )
        return ENGINE_INTERNAL
    if not _AKQUANT_MIN <= version < _AKQUANT_MAX:
        logger.warning(
            "akquant %s is outside the supported range 0.4.x; using the internal replay",
            ".".join(str(part) for part in version),
        )
        return ENGINE_INTERNAL
    return ENGINE_AKQUANT


def restrict_schedule(
    schedule: dict[pd.Timestamp, dict[str, float]],
    available: set[str],
) -> tuple[dict[pd.Timestamp, dict[str, float]], list[str]]:
    """把权重里没有行情的标的中性化（视为现金），并返回被剔除的标的。"""
    restricted: dict[pd.Timestamp, dict[str, float]] = {}
    dropped: set[str] = set()
    for day, weights in schedule.items():
        kept = {symbol: weight for symbol, weight in weights.items() if symbol in available}
        dropped.update(set(weights) - set(kept))
        restricted[pd.Timestamp(day)] = kept
    return restricted, sorted(dropped)


def summarize_equity(
    equity: pd.Series,
    as_of_date: str,
    engine: str,
    trades: int | None = None,
    rejected_orders: int | None = None,
) -> CurveStats | None:
    """把权益曲线汇总为 ``CurveStats``（周频年化，与现有口径一致）。"""
    values = equity.astype(float).dropna()
    values = values[values > 0]
    if len(values) < _MIN_WEEKS:
        return None
    total = values.iloc[-1] / values.iloc[0] - 1.0
    span_days = (values.index[-1] - values.index[0]).total_seconds() / 86400.0
    annualized = (
        (1.0 + total) ** (365.25 / span_days) - 1.0 if span_days > 0 else 0.0
    )
    returns = values.pct_change().dropna()
    std = float(returns.std(ddof=1)) if len(returns) > 1 else 0.0
    sharpe = float(returns.mean() / std * math.sqrt(52.0)) if std > 0 else 0.0
    nav = values / values.iloc[0]
    drawdown = nav / nav.cummax() - 1.0

    def trailing(weeks: int) -> float | None:
        if len(nav) <= weeks:
            return None
        return float(nav.iloc[-1] / nav.iloc[-1 - weeks] - 1.0)

    return CurveStats(
        as_of_date=str(as_of_date),
        window_start=str(pd.Timestamp(values.index[0]).date()),
        weeks=len(values) - 1,
        ret_4w=trailing(4),
        ret_12w=trailing(12),
        ret_26w=trailing(26),
        sharpe_annualized=sharpe,
        max_drawdown=float(drawdown.min()),
        current_drawdown=float(drawdown.iloc[-1]),
        engine=engine,
        total_return=float(total),
        annualized_return=float(annualized),
        trades=trades,
        rejected_orders=rejected_orders,
    )


def internal_curve_stats(
    weekly_close: dict[str, pd.Series],
    schedule: dict[pd.Timestamp, dict[str, float]],
    as_of_date: str,
) -> CurveStats | None:
    """原有的简化回放：每周权重 × 下一周收益，现金 0%。"""
    dates = sorted(schedule)
    if len(dates) < _MIN_WEEKS:
        return None
    equity = [1.0]
    used_dates = [dates[0]]
    for index in range(len(dates) - 1):
        weights = schedule[dates[index]]
        period_return = 0.0
        for symbol, weight in weights.items():
            series = weekly_close.get(symbol)
            if series is None:
                continue
            p0 = series.get(dates[index])
            p1 = series.get(dates[index + 1])
            if p0 is None or p1 is None or pd.isna(p0) or pd.isna(p1) or p0 == 0:
                continue
            period_return += weight * (float(p1) / float(p0) - 1.0)
        equity.append(equity[-1] * (1.0 + period_return))
        used_dates.append(dates[index + 1])
    return summarize_equity(
        pd.Series(equity, index=pd.DatetimeIndex(used_dates)),
        as_of_date,
        ENGINE_INTERNAL,
    )


def _slippage_policy(value: float) -> dict[str, Any] | None:
    return {"type": "percent", "value": float(value)} if value else None


def akquant_curve_stats(
    weekly_ohlcv: dict[str, pd.DataFrame],
    schedule: dict[pd.Timestamp, dict[str, float]],
    cfg: dict,
    as_of_date: str,
) -> CurveStats | None:
    """用 AKQuant 对同一套周度权重做事件驱动回测。"""
    from akquant import BacktestConfig, Strategy, StrategyConfig, run_backtest
    from akquant.backtest.fill_mode import CurrentClose

    dates = sorted(schedule)
    if len(dates) < 2 or not weekly_ohlcv:
        return None
    initial_cash = float(cfg.get("backtest_initial_cash") or 1_000_000.0)
    commission = float(cfg.get("backtest_commission_rate") or 0.0)
    slippage = _slippage_policy(float(cfg.get("backtest_slippage") or 0.0))
    timezone = str(cfg.get("backtest_timezone") or "America/New_York")
    days_per_year = float(cfg.get("backtest_days_per_year") or 52.0)
    tolerance = float(cfg.get("backtest_rebalance_tolerance") or 0.0)

    class WeightScheduleStrategy(Strategy):
        def on_cross_section(self, trading_date, timestamp) -> None:
            key = pd.Timestamp(trading_date).normalize()
            weights = schedule.get(key)
            if not weights:
                return
            total = sum(weights.values())
            if total > 1.0 + 1e-9:
                weights = {symbol: weight / total for symbol, weight in weights.items()}
            self.rebalance_weights(
                weights,
                liquidate_unmentioned=True,
                rebalance_tolerance=tolerance,
            )

    result = run_backtest(
        data=weekly_ohlcv,
        strategy=WeightScheduleStrategy(),
        symbols=list(weekly_ohlcv),
        initial_cash=initial_cash,
        start_time=str(dates[0].date()),
        fill_policy=CurrentClose(),
        lot_size=1,
        t_plus_one=False,
        config=BacktestConfig(
            strategy_config=StrategyConfig(
                initial_cash=initial_cash,
                commission_rate=commission,
                slippage=slippage,
                enable_fractional_shares=True,
                exit_on_last_bar=False,
                volume_limit_pct=1.0,
            ),
            timezone=timezone,
            days_per_year=days_per_year,
            risk_free_rate=0.0,
            show_progress=False,
        ),
        show_progress=False,
    )
    equity = result.equity_curve
    if equity.empty:
        return None
    equity = equity[equity.index.tz_localize(None).normalize() >= dates[0]]
    orders = result.orders_df
    rejected = (
        int((orders["status"].astype(str).str.lower() == "rejected").sum())
        if not orders.empty
        else 0
    )
    version = _akquant_version() or (0,)
    return summarize_equity(
        equity,
        as_of_date,
        engine="akquant " + ".".join(str(part) for part in version),
        trades=int(len(result.trades_df)),
        rejected_orders=rejected,
    )
