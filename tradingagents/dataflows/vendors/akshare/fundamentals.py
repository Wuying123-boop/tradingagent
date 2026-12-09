"""AKShare 基本面：A 股财务报表与公司概览。

报表通过 AKShare 取自东财 F10 端点。东财给每份报告标注的是公告日期
（``NOTICE_DATE``），而不只是其覆盖的报告期，所以历史运行可以拿到在分析日
实际已公开的数字，不必像无日期标注的 Yahoo 供应商那样直接扣留报表。

概览（``get_fundamentals``）混合了当前时点的公司资料与最新报告的指标，
因此对过去日期按 Yahoo 供应商遵循的同一规则扣留
（``date_window.withhold_live_profile``）。
"""

from __future__ import annotations

import pandas as pd

from tradingagents.dataflows.date_window import (
    withhold_live_profile,
    withhold_undated_statements,
)
from tradingagents.dataflows.errors import NoMarketDataError

from .common import (
    a_share_listing,
    call,
    cell,
    em_symbol,
    import_akshare,
    markdown_table,
    to_date,
)

# 精选的报表行。东财每份报表返回 300+ 列，多数细节交易决策根本不会读；
# 每个条目列出同一行在不同 API 版本中用过的英文与中文拼写。
_BALANCE_FIELDS = (
    ("Total Assets", ("TOTAL_ASSETS", "资产总计")),
    ("Total Liabilities", ("TOTAL_LIABILITIES", "负债合计")),
    ("Total Equity", ("TOTAL_EQUITY", "所有者权益(或股东权益)合计")),
    ("Equity (Parent)", ("TOTAL_PARENT_EQUITY", "归属于母公司所有者权益合计")),
    ("Cash", ("MONETARYFUNDS", "货币资金")),
    ("Receivables", ("ACCOUNTS_RECE", "应收账款")),
    ("Inventory", ("INVENTORY", "存货")),
    ("Fixed Assets", ("FIXED_ASSET", "固定资产")),
    ("Goodwill", ("GOODWILL", "商誉")),
    ("Short-term Loans", ("SHORT_LOAN", "短期借款")),
    ("Long-term Loans", ("LONG_LOAN", "长期借款")),
    ("Payables", ("ACCOUNTS_PAYABLE", "应付账款")),
)

_INCOME_FIELDS = (
    ("Total Revenue", ("TOTAL_OPERATE_INCOME", "营业总收入")),
    ("Operating Revenue", ("OPERATE_INCOME", "营业收入")),
    ("Operating Cost", ("OPERATE_COST", "营业成本")),
    ("Operating Profit", ("OPERATE_PROFIT", "营业利润")),
    ("Total Profit", ("TOTAL_PROFIT", "利润总额")),
    ("Net Profit", ("NETPROFIT", "净利润")),
    ("Net Profit (Parent)", ("PARENT_NETPROFIT", "归属于母公司所有者的净利润")),
    ("Basic EPS", ("BASIC_EPS", "基本每股收益")),
    ("Diluted EPS", ("DILUTED_EPS", "稀释每股收益")),
    ("Selling Expense", ("SALE_EXPENSE", "销售费用")),
    ("Admin Expense", ("MANAGE_EXPENSE", "管理费用")),
    ("Finance Expense", ("FINANCE_EXPENSE", "财务费用")),
)

_CASHFLOW_FIELDS = (
    ("Operating Cash Flow", ("NETCASH_OPERATE", "经营活动产生的现金流量净额")),
    ("Investing Cash Flow", ("NETCASH_INVEST", "投资活动产生的现金流量净额")),
    ("Financing Cash Flow", ("NETCASH_FINANCE", "筹资活动产生的现金流量净额")),
    ("Cash Increase", ("CCE_ADD", "现金及现金等价物净增加额")),
    ("Cash from Sales", ("SALES_SERVICES", "销售商品、提供劳务收到的现金")),
    ("Capex", ("CONSTRUCT_LONG_ASSET", "购建固定资产、无形资产和其他长期资产支付的现金")),
)

_MAX_PERIODS = 8
_OVERVIEW_ROWS = 40

# 从财务摘要中保留的指标；只要标签包含下列任一子串就保留，
# 这样对 AKShare 各版本之间的小幅标签变动更稳健。
_KEY_INDICATORS = (
    "营业总收入",
    "营业收入",
    "归母净利润",
    "扣非净利润",
    "净利润",
    "每股收益",
    "每股净资产",
    "净资产收益率",
    "总资产收益率",
    "毛利率",
    "净利率",
    "资产负债率",
    "流动比率",
    "速动比率",
    "经营现金流",
    "同比增长",
)


def _resolved_columns(frame: pd.DataFrame, fields) -> list[tuple[str, str]]:
    """``frame`` 中存在的 ``(标签, 列名)`` 对，按精选顺序排列。"""
    resolved = []
    for label, names in fields:
        for name in names:
            if name in frame.columns:
                resolved.append((label, name))
                break
    return resolved


def _statement(
    ticker: str,
    freq: str,
    as_of_date: str | None,
    title: str,
    fields,
    quarterly_name: str,
    annual_name: str,
) -> str:
    canonical, exchange, code = a_share_listing(ticker, "statements")
    ak = import_akshare()
    annual = str(freq).lower() == "annual"
    func = getattr(ak, annual_name if annual else quarterly_name)
    source = annual_name if annual else quarterly_name

    frame = call(f"{title} for {canonical}", func, symbol=em_symbol(exchange, code))
    if frame is None or frame.empty or "REPORT_DATE" not in frame.columns:
        raise NoMarketDataError(ticker, canonical, f"AKShare returned no {title.lower()} rows")

    frame = frame.copy()
    frame["_period"] = frame["REPORT_DATE"].map(to_date)
    frame = frame[frame["_period"].notna()]

    as_of = to_date(as_of_date)
    if as_of is not None:
        frame = frame[frame["_period"] <= as_of]
        notices = frame["NOTICE_DATE"].map(to_date) if "NOTICE_DATE" in frame.columns else None
        if notices is not None and notices.notna().any():
            # 公告日期才是点时间真相：一份报告期在 ``as_of`` 之前结束的报表，
            # 也可能在之后才披露，服务它会向回测泄漏未来信息。
            frame = frame[notices.notna() & (notices <= as_of)]
            point_in_time = f"only reports announced by {as_of.isoformat()}"
        else:
            withheld = withhold_undated_statements(as_of_date, canonical, title)
            if withheld:
                return withheld
            point_in_time = f"periods through {as_of.isoformat()}"
    else:
        point_in_time = "all available periods"

    if frame.empty:
        raise NoMarketDataError(
            ticker, canonical, f"no {title.lower()} announced by {as_of_date}"
        )

    frame = frame.sort_values("_period", ascending=False).head(_MAX_PERIODS)
    columns = _resolved_columns(frame, fields)
    if not columns:
        raise NoMarketDataError(ticker, canonical, f"AKShare {title.lower()} has no recognised fields")

    headers = ["Period", "Report", *(label for label, _ in columns)]
    rows = [
        [row["_period"].isoformat(), cell(row.get("REPORT_TYPE")), *(cell(row[col]) for _, col in columns)]
        for _, row in frame.iterrows()
    ]

    header = (
        f"# {title} for {canonical} ({freq}) [AKShare]\n"
        f"- Source: AKShare · Eastmoney F10 · {source}\n"
        f"- Point in time: {point_in_time}\n"
        f"- Units: CNY, as reported by the company\n"
        f"- Showing the latest {len(frame)} periods\n\n"
    )
    return header + markdown_table(headers, rows)


def get_balance_sheet(
    ticker: str,
    freq: str = "quarterly",
    as_of_date: str | None = None,
) -> str:
    """A 股资产负债表，按公告日期标注。"""
    return _statement(
        ticker, freq, as_of_date, "Balance Sheet", _BALANCE_FIELDS,
        "stock_balance_sheet_by_report_em", "stock_balance_sheet_by_yearly_em",
    )


def get_cashflow(
    ticker: str,
    freq: str = "quarterly",
    as_of_date: str | None = None,
) -> str:
    """A 股现金流量表，按公告日期标注。"""
    return _statement(
        ticker, freq, as_of_date, "Cash Flow", _CASHFLOW_FIELDS,
        "stock_cash_flow_sheet_by_report_em", "stock_cash_flow_sheet_by_yearly_em",
    )


def get_income_statement(
    ticker: str,
    freq: str = "quarterly",
    as_of_date: str | None = None,
) -> str:
    """A 股利润表，按公告日期标注。"""
    return _statement(
        ticker, freq, as_of_date, "Income Statement", _INCOME_FIELDS,
        "stock_profit_sheet_by_report_em", "stock_profit_sheet_by_yearly_em",
    )


def _financial_abstract(ak, code: str) -> str | None:
    """最新报告的指标；该补充数据不可用时返回 None。"""
    try:
        frame = ak.stock_financial_abstract(symbol=code)
    except Exception:
        # 仅作补充：单凭公司资料仍是一份有用的概览，
        # 所以这一处抓取出错不会让整个调用失败。
        return None
    if frame is None or frame.empty or "指标" not in frame.columns:
        return None

    periods = [str(c) for c in frame.columns if str(c) not in ("选项", "指标")]
    if not periods:
        return None
    # AKShare 按最新在前列出报告期；只展示最近两期。
    shown = periods[:2]

    labels = frame["指标"].astype(str)
    mask = labels.map(lambda text: any(token in text for token in _KEY_INDICATORS))
    subset = frame[mask] if mask.any() else frame

    headers = ["Indicator", *shown]
    rows = [
        [cell(row["指标"]), *(cell(row[period]) for period in shown)]
        for _, row in subset.head(_OVERVIEW_ROWS).iterrows()
    ]
    return f"## Key financial indicators (latest reported periods)\n\n{markdown_table(headers, rows)}"


def get_fundamentals(ticker: str, as_of_date: str | None = None) -> str:
    """A 股公司资料加上最新报告的关键指标。"""
    canonical, _, code = a_share_listing(ticker, "fundamentals")

    # 市值和公司资料都是当前时点的值，没有历史版本，
    # 所以过去日期只会得到共用的扣留说明。
    withheld = withhold_live_profile(as_of_date, canonical)
    if withheld:
        return withheld

    ak = import_akshare()
    sections: list[str] = []

    profile = call("company profile", ak.stock_individual_info_em, symbol=code)
    if profile is not None and not profile.empty and {"item", "value"} <= set(profile.columns):
        rows = [[cell(row["item"]), cell(row["value"])] for _, row in profile.iterrows()]
        sections.append("## Company profile\n\n" + markdown_table(["Item", "Value"], rows))

    abstract = _financial_abstract(ak, code)
    if abstract:
        sections.append(abstract)

    if not sections:
        raise NoMarketDataError(ticker, canonical, "AKShare returned no fundamental fields")

    return f"# Company Fundamentals for {canonical} [AKShare]\n\n" + "\n\n".join(sections)
