"""量化因子分析师确定性输入的结构化结果。

量化因子流水线在 LLM 之外计算数字：内置自适应轮动（Adaptive Rotation）
引擎产出目标权重、分组排名与市场状态，简化的每周回放产出策略曲线统计。
这些模型承载这些数字，``render_factor_report`` 则把它们变成分析师模型
被允许阅读的确定性 markdown 块——它可以解读这些数字，但绝不能自己编造。
"""

from __future__ import annotations

from pydantic import BaseModel


class QuantFactorResult(BaseModel):
    """单个 ticker 在 Adaptive Rotation 策略中的位置。"""

    ticker: str
    trade_date: str
    in_universe: bool
    target_weight: float
    asset_group: str | None = None
    group_active: bool = False
    group_rank: int | None = None
    group_count: int = 0
    group_excess_return: float | None = None
    zscore: float | None = None
    rank_in_group: int | None = None
    group_size: int = 0
    regime_state: str = "unknown"
    group_cap: float = 0.0
    cash_floor: float = 0.0
    cash_weight: float = 0.0
    invested_weight: float = 0.0
    exception_asset: bool = False


class CurveStats(BaseModel):
    """策略周度回放/回测曲线的汇总统计。"""

    as_of_date: str
    window_start: str
    weeks: int
    ret_4w: float | None = None
    ret_12w: float | None = None
    ret_26w: float | None = None
    sharpe_annualized: float | None = None
    max_drawdown: float | None = None
    current_drawdown: float | None = None
    # 引擎与执行信息：旧缓存没有这些字段时按内部回放处理。
    engine: str = "internal"
    total_return: float | None = None
    annualized_return: float | None = None
    trades: int | None = None
    rejected_orders: int | None = None


def _pct(value: float | None, digits: int = 1) -> str:
    return "n/a" if value is None else f"{value * 100:.{digits}f}%"


def _num(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_factor_report(
    result: QuantFactorResult,
    curve_stats: CurveStats | None,
    ticker: str,
    trade_date: str,
) -> str:
    """把确定性的因子证据块渲染为 markdown。

    量化因子分析师报告中的每个数字都可追溯到本块；模型只能转述并
    解读它，不得自行添加任何数字。
    """
    lines = [
        f"## Quant factor snapshot — {ticker} as of {trade_date}",
        "",
        "### Position in the Adaptive Rotation strategy",
    ]
    if not result.in_universe:
        lines.append(
            f"- {ticker} is NOT one of the strategy's tradable symbols; the "
            "strategy takes no position in it."
        )
    else:
        lines.append(f"- Asset group: {result.asset_group} "
                     f"({'active' if result.group_active else 'inactive'} this week)")
        if result.target_weight > 0:
            lines.append(
                f"- Target weight: {_pct(result.target_weight)} of the strategy portfolio"
                + (" (entered through the exception framework)" if result.exception_asset else "")
            )
        else:
            lines.append("- Target weight: 0.0% — the strategy holds no position in this ticker")

    lines.append("")
    lines.append("### Group strength (12-week risk-adjusted excess return vs QQQ)")
    if result.asset_group and result.group_rank is not None:
        lines.append(
            f"- {result.asset_group} ranks #{result.group_rank} of {result.group_count} groups"
            + (f" (excess return {_pct(result.group_excess_return)})"
               if result.group_excess_return is not None else "")
        )
    else:
        lines.append("- n/a (ticker outside the strategy universe)")

    lines.append("")
    lines.append("### Intra-group momentum (residual-momentum Z-score)")
    if result.zscore is not None:
        lines.append(
            f"- Z-score {_num(result.zscore)}; rank {result.rank_in_group} of "
            f"{result.group_size} within {result.asset_group}"
        )
    else:
        lines.append("- n/a (group not ranked this week or insufficient history)")

    lines.extend([
        "",
        "### Market regime and risk constraints",
        f"- Effective regime state: {result.regime_state}",
        f"- Per-group cap: {_pct(result.group_cap)}; cash floor: {_pct(result.cash_floor)}",
        f"- Portfolio posture: {_pct(result.invested_weight)} invested, "
        f"{_pct(result.cash_weight)} cash",
    ])

    lines.append("")
    lines.append("### Strategy curve (weekly)")
    if curve_stats is None:
        lines.append("- unavailable: the weekly curve could not be computed this run")
    else:
        details = [curve_stats.engine or "internal"]
        if curve_stats.trades is not None:
            details.append(f"{curve_stats.trades} trades")
        if curve_stats.rejected_orders:
            details.append(f"{curve_stats.rejected_orders} rejected orders")
        lines.extend([
            f"- Engine: {' · '.join(details)}",
            f"- Window: {curve_stats.window_start} → {curve_stats.as_of_date} "
            f"({curve_stats.weeks} weekly periods)",
            "",
            "| Metric | Value |",
            "| --- | --- |",
            f"| Total return | {_pct(curve_stats.total_return)} |",
            f"| Annualized return | {_pct(curve_stats.annualized_return)} |",
            f"| Return, last 4 weeks | {_pct(curve_stats.ret_4w)} |",
            f"| Return, last 12 weeks | {_pct(curve_stats.ret_12w)} |",
            f"| Return, last 26 weeks | {_pct(curve_stats.ret_26w)} |",
            f"| Annualized Sharpe (weekly × √52) | {_num(curve_stats.sharpe_annualized)} |",
            f"| Max drawdown | {_pct(curve_stats.max_drawdown)} |",
            f"| Current drawdown | {_pct(curve_stats.current_drawdown)} |",
        ])

    if curve_stats is not None and (curve_stats.engine or "").startswith("akquant"):
        curve_note = (
            "- Curve statistics come from an AKQuant event-driven backtest on weekly "
            "bars with the configured commission and slippage; target weights are the "
            "Adaptive Rotation engine's weekly weights."
        )
    else:
        curve_note = (
            "- Curve statistics come from a simplified replay: weekly rebalancing, each "
            "week's engine run starts flat (no position or stop-loss state carried over), "
            "cash earns 0%, and transaction costs are ignored. It indicates the factor's "
            "recent behaviour, not a tradable track record."
        )

    lines.extend([
        "",
        "### Data provenance and caveats",
        "- Prices: daily closes from the TradingAgents data layer (yfinance vendor), "
        f"truncated at {trade_date} so no future data leaks in, then aggregated to "
        "weekly bars labelled by the week's last trading day.",
        curve_note,
    ])
    return "\n".join(lines)
