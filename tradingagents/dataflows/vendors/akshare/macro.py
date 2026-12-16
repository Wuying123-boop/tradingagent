"""AKShare 宏观：FRED 供应商没有覆盖的中国大陆数据系列。

FRED 覆盖美国和欧元区；这些系列（CPI、PPI、PMI、LPR、货币供应量、GDP、
社会融资、调查失业率）才是一次 A 股决策真正需要的。``cn_`` 别名前缀把两家
供应商区分开：美国别名仍路由到 FRED，中国别名则来到这里。

这些信息源发布的是报告期，而非发布日期，所以历史运行会先假定一个保守的
发布滞后，再视为公开。报告会明说这个假定，而不是让它隐含。
"""

from __future__ import annotations

from datetime import timedelta

import pandas as pd

from tradingagents.dataflows.date_window import is_historical
from tradingagents.dataflows.errors import VendorNotConfiguredError

from .common import call, cell, import_akshare, markdown_table, period_end, to_date

_DEFAULT_LOOKBACK_DAYS = 365
_MAX_ROWS = 40

# 别名 -> (AKShare 函数, 标题, 假定的发布滞后天数)。
# LPR 不需要滞后：它的``日期``列本身就是利率调整/公告日。
# 函数名按 akshare 1.20 的接口：旧版的 macro_china_lpr / money_supply /
# shrzgm 已被 interest_rate_lpr_em 等替代。
_MACRO_SERIES: dict[str, tuple[str, str, int]] = {
    "cn_cpi": ("macro_china_cpi", "China CPI (monthly)", 25),
    "cn_ppi": ("macro_china_ppi", "China PPI (monthly)", 25),
    "cn_pmi": ("macro_china_pmi", "China PMI (monthly)", 1),
    "cn_lpr": ("interest_rate_lpr_em", "China Loan Prime Rate", 0),
    "cn_m2": ("macro_china_money_supply_em", "China Money Supply M0/M1/M2", 30),
    "cn_money_supply": ("macro_china_money_supply_em", "China Money Supply M0/M1/M2", 30),
    "cn_gdp": ("macro_china_gdp", "China GDP (quarterly, cumulative)", 75),
    "cn_social_financing": (
        "macro_china_social_financing", "China Aggregate Financing (monthly)", 30
    ),
    "cn_unemployment": ("macro_china_urban_unemployment", "China Surveyed Urban Unemployment", 30),
}

_DATE_COLUMNS = ("月份", "季度", "TRADE_DATE", "date", "日期", "时间")


def _series(indicator: str) -> tuple[str, str, str, int]:
    """中国宏观别名返回 ``(别名, 函数, 标题, 滞后)``。"""
    alias = str(indicator or "").strip().lower().replace(" ", "_").replace("-", "_")
    entry = _MACRO_SERIES.get(alias)
    if entry is None:
        raise VendorNotConfiguredError(
            "AKShare serves China macro aliases only "
            f"({', '.join(sorted(_MACRO_SERIES))}); {indicator!r} is left to FRED."
        )
    return alias, *entry


def _date_column(frame: pd.DataFrame) -> str | None:
    """保存观测期的那一列。"""
    for name in _DATE_COLUMNS:
        if name in frame.columns:
            return name
    for name in frame.columns:
        if str(name).upper() in ("DATE", "REPORT_DATE"):
            return name
    return None


def _normalise(frame: pd.DataFrame) -> pd.DataFrame:
    """把长表格式的 ``date/item/value`` 失业率信息源摊平成宽表。"""
    frame = frame.copy()
    frame.columns = [str(column).strip() for column in frame.columns]
    if {"date", "item", "value"} <= set(frame.columns):
        frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
        frame["item"] = frame["item"].astype(str).str.strip()
        wide = frame.pivot_table(index="date", columns="item", values="value", aggfunc="first")
        wide = wide.reset_index()
        wide.columns = [str(column) for column in wide.columns]
        return wide
    return frame


def get_macro_indicators(
    indicator: str,
    as_of_date: str | None,
    look_back_days: int | None = None,
) -> str:
    """把中国宏观序列渲染为格式化 markdown 报告。"""
    alias, func_name, title, lag = _series(indicator)
    ak = import_akshare()

    frame = call(title, getattr(ak, func_name))
    if frame is None or frame.empty:
        return f"## {title} ({alias}) [AKShare]\n\nAKShare returned no rows for this series."

    frame = _normalise(frame)
    date_column = _date_column(frame)
    if date_column is None:
        return (
            f"## {title} ({alias}) [AKShare]\n\n"
            "AKShare returned no date column, so the series cannot be windowed by date."
        )

    as_of = to_date(as_of_date)
    periods = frame[date_column].map(period_end)
    work = frame[periods.notna()].copy()
    work["_period"] = periods[periods.notna()]

    if as_of is not None:
        work = work[work["_period"] <= as_of]
        if lag and is_historical(as_of_date):
            # 月度数据通常在该月结束数周后才公布；
            # 历史运行不得读到当时尚未公开的值。
            public = work["_period"].map(lambda day: day + timedelta(days=lag))
            work = work[public <= as_of]
        window_start = as_of - timedelta(days=look_back_days or _DEFAULT_LOOKBACK_DAYS)
        work = work[work["_period"] >= window_start]

    work = work.sort_values("_period")
    truncated = len(work) > _MAX_ROWS
    if truncated:
        work = work.tail(_MAX_ROWS)

    window = (
        f"{window_start.isoformat() if as_of is not None else 'earliest'} to "
        f"{as_of.isoformat() if as_of is not None else 'latest'}"
    )
    header = (
        f"## {title} ({alias}) [AKShare]\n"
        f"- Source: AKShare · {func_name}\n"
        f"- Window: {window}\n"
    )
    if lag and is_historical(as_of_date):
        header += f"- Point in time: releases are assumed public {lag} day(s) after the period ends\n"
    if truncated:
        header += f"- Showing the most recent {_MAX_ROWS} observations\n"

    if work.empty:
        return header + f"\nNo observations in this window as of {as_of_date}.\n"

    display = work.drop(columns=["_period"])
    display = display[[date_column, *(c for c in display.columns if c != date_column)]]
    headers = [str(column) for column in display.columns]
    rows = [[cell(value) for value in row] for row in display.itertuples(index=False, name=None)]

    latest = display.iloc[-1]
    latest_bits = " | ".join(
        f"{column}={cell(latest[column])}" for column in display.columns if column != date_column
    )
    header += f"\n**Latest ({cell(latest[date_column])}):** {latest_bits}\n\n"
    return header + markdown_table(headers, rows)
