from tradingagents.dataflows.date_window import withhold_live_profile, withhold_undated_statements
from tradingagents.dataflows.vendors.alpha_vantage.common import _make_api_request


def get_fundamentals(ticker: str, as_of_date: str = None) -> str:
    """
    使用 Alpha Vantage 获取给定 ticker 的完整基本面数据。

    OVERVIEW 只提供当前时点的值，没有历史版本，所以过去的 ``as_of_date``
    会扣留它，而不是把决策后的数字泄漏进回测（#1300）；下面不带公告日期的
    报表端点同样如此。

    Args:
        ticker (str): 公司 ticker 代码
        as_of_date (str): 分析日期，yyyy-mm-dd

    Returns:
        str: 公司概览数据，包含财务比率和关键指标
    """
    withheld = withhold_live_profile(as_of_date, ticker)
    if withheld:
        return withheld

    params = {
        "symbol": ticker,
    }

    return _make_api_request("OVERVIEW", params)


def get_balance_sheet(ticker: str, freq: str = "quarterly", as_of_date: str = None):
    """使用 Alpha Vantage 获取给定 ticker 的资产负债表数据。"""
    withheld = withhold_undated_statements(as_of_date, ticker, "Balance Sheet")
    if withheld:
        return withheld
    return _make_api_request("BALANCE_SHEET", {"symbol": ticker})


def get_cashflow(ticker: str, freq: str = "quarterly", as_of_date: str = None):
    """使用 Alpha Vantage 获取给定 ticker 的现金流量表数据。"""
    withheld = withhold_undated_statements(as_of_date, ticker, "Cash Flow")
    if withheld:
        return withheld
    return _make_api_request("CASH_FLOW", {"symbol": ticker})


def get_income_statement(ticker: str, freq: str = "quarterly", as_of_date: str = None):
    """使用 Alpha Vantage 获取给定 ticker 的利润表数据。"""
    withheld = withhold_undated_statements(as_of_date, ticker, "Income Statement")
    if withheld:
        return withheld
    return _make_api_request("INCOME_STATEMENT", {"symbol": ticker})

