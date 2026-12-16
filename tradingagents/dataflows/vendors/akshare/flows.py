"""南向/北向资金流：东财沪深港通历史数据。

单位沿用东财返回的亿元。历史运行按分析日截断，避免读到之后的资金流。
"""

from __future__ import annotations

from contextlib import suppress

from tradingagents.dataflows.errors import NoMarketDataError, VendorNotConfiguredError

from .common import call, cell, import_akshare, markdown_table, to_date

_DIRECTIONS = {
    "southbound": "南向资金",
    "northbound": "北向资金",
}

_COLUMNS = (
    ("日期", "Date"),
    ("当日成交净买额", "Net buy (100M)"),
    ("买入成交额", "Buy (100M)"),
    ("卖出成交额", "Sell (100M)"),
    ("历史累计净买额", "Cumulative net buy (as reported)"),
    ("持股市值", "Holdings (100M)"),
)

_MAX_ROWS = 30


def _value(source: str, row) -> str:
    value = row[source]
    if source == "持股市值":
        # 东财的持股市值以元为单位，统一换算成亿元，避免与净买额混用。
        with suppress(TypeError, ValueError):
            value = float(value) / 1e8
    return cell(value)


def get_fund_flows(
    direction: str = "southbound",
    as_of_date: str | None = None,
    look_back_days: int | None = None,
) -> str:
    """南向（港股通）或北向（沪深股通）资金流报告。"""
    key = str(direction or "").strip().lower().replace("-", "_")
    label = _DIRECTIONS.get(key)
    if label is None:
        raise VendorNotConfiguredError(
            f"unknown fund-flow direction {direction!r}; use 'southbound' or 'northbound'"
        )

    ak = import_akshare()
    frame = call(f"{label}", ak.stock_hsgt_hist_em, symbol=label)
    if frame is None or frame.empty or "日期" not in frame.columns:
        raise NoMarketDataError("fund flows", label, "AKShare returned no rows")

    work = frame.copy()
    work["_date"] = work["日期"].map(to_date)
    work = work[work["_date"].notna()]
    as_of = to_date(as_of_date)
    if as_of is not None:
        work = work[work["_date"] <= as_of]
    if work.empty:
        raise NoMarketDataError("fund flows", label, f"no rows on or before {as_of_date}")

    limit = max(1, int(look_back_days or _MAX_ROWS))
    work = work.sort_values("_date").tail(limit)

    columns = [(source, title) for source, title in _COLUMNS if source in work.columns]
    headers = [title for _, title in columns]
    rows = [
        [_value(source, row) for source, _ in columns]
        for _, row in work.iterrows()
    ]
    latest = rows[-1]
    latest_text = " | ".join(
        f"{header}={value}" for header, value in zip(headers, latest, strict=False)
    )
    return (
        f"## {label} flows [AKShare]\n"
        f"- Source: Eastmoney 沪深港通历史数据\n"
        f"- Units: net buys/sells in 亿元; holdings converted from 元 to 亿元; "
        f"cumulative net buy kept as reported by the source\n"
        f"- Window: {work['_date'].iloc[0].isoformat()} → {work['_date'].iloc[-1].isoformat()}\n"
        f"- Latest: {latest_text}\n\n"
        + markdown_table(headers, rows)
    )
