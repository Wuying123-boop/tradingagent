"""The AKShare vendor: A-share statements, overview and China macro.

No network and no AKShare install is required: the module's lazy import is
replaced with a stub, so these tests pin the point-in-time filtering, the
fallback contract for non-A-share tickers and the report shaping.
"""

from __future__ import annotations

import builtins
import datetime

import pandas as pd
import pytest

import tradingagents.dataflows.vendors.akshare.common as ak_common
import tradingagents.dataflows.vendors.akshare.flows as ak_flows
import tradingagents.dataflows.vendors.akshare.fundamentals as ak_fund
import tradingagents.dataflows.vendors.akshare.macro as ak_macro
import tradingagents.dataflows.vendors.akshare.sentiment as ak_sentiment
from tradingagents.dataflows.errors import VendorNotConfiguredError
from tradingagents.dataflows.router import VENDOR_METHODS


class _FakeAK:
    """Stands in for the imported ``akshare`` module."""

    def __init__(self, **functions):
        self.__dict__.update(functions)


@pytest.mark.unit
def test_statements_keep_only_reports_announced_by_the_run_date(monkeypatch):
    frame = pd.DataFrame({
        "REPORT_DATE": ["2024-09-30", "2024-06-30", "2024-03-31"],
        "NOTICE_DATE": ["2024-10-25", "2024-08-20", "2024-04-25"],
        "REPORT_TYPE": ["三季报", "中报", "一季报"],
        "TOTAL_ASSETS": [1, 2, 3],
    })
    fake = _FakeAK(stock_balance_sheet_by_report_em=lambda symbol: frame)
    monkeypatch.setattr(ak_fund, "import_akshare", lambda: fake)

    out = ak_fund.get_balance_sheet("600519.SS", "quarterly", "2024-08-01")

    # The Q2 report covers a period before the run date but was only announced
    # on 2024-08-20, so it must not appear in a 2024-08-01 analysis.
    assert "2024-03-31" in out
    assert "2024-06-30" not in out
    assert "2024-09-30" not in out


@pytest.mark.unit
def test_a_historical_statement_without_announcement_dates_is_withheld(monkeypatch):
    frame = pd.DataFrame({
        "REPORT_DATE": ["2024-06-30"],
        "REPORT_TYPE": ["中报"],
        "TOTAL_ASSETS": [1],
    })
    fake = _FakeAK(stock_balance_sheet_by_report_em=lambda symbol: frame)
    monkeypatch.setattr(ak_fund, "import_akshare", lambda: fake)

    out = ak_fund.get_balance_sheet("600519", "quarterly", "2024-08-01")

    assert "withheld" in out.lower()


@pytest.mark.unit
def test_a_share_attention_filters_by_analysis_date(monkeypatch):
    focus = pd.DataFrame({
        "交易日": ["2024-07-31", "2024-08-30"],
        "用户关注指数": [80.0, 90.0],
    })
    institutional = pd.DataFrame({
        "交易日": ["2024-07-31", "2024-08-30"],
        "机构参与度": [50.0, 60.0],
    })
    fake = _FakeAK(
        stock_comment_detail_scrd_focus_em=lambda symbol: focus,
        stock_comment_detail_zlkp_jgcyd_em=lambda symbol: institutional,
    )
    monkeypatch.setattr(ak_sentiment, "import_akshare", lambda: fake)

    out = ak_sentiment.get_attention_block("600519.SS", "2024-08-01")
    assert "2024-07-31" in out
    assert "2024-08-30" not in out
    assert "用户关注指数" in out
    assert "机构参与度" in out


@pytest.mark.unit
def test_hk_popularity_rank_is_live_only(monkeypatch):
    rank = pd.DataFrame({
        "item": ["rank", "marketAllCount", "rankChange", "calcTime"],
        "value": [1, 2811, 0, "2026-12-10 10:42:00"],
    })
    fake = _FakeAK(stock_hk_hot_rank_latest_em=lambda symbol: rank)
    monkeypatch.setattr(ak_sentiment, "import_akshare", lambda: fake)

    live = ak_sentiment.get_attention_block(
        "0700.HK", datetime.date.today().isoformat()
    )
    assert "#1 of 2811" in live

    historical = ak_sentiment.get_attention_block("0700.HK", "2024-01-01")
    assert historical == ""


@pytest.mark.unit
def test_non_cn_tickers_have_no_eastmoney_attention():
    assert ak_sentiment.get_attention_block("AAPL", "2026-12-10") == ""


@pytest.mark.unit
def test_fund_flows_filter_by_analysis_date(monkeypatch):
    frame = pd.DataFrame({
        "日期": ["2026-11-28", "2026-12-01", "2026-12-10"],
        "当日成交净买额": [1.0, 2.0, 3.0],
        "买入成交额": [10.0, 20.0, 30.0],
        "卖出成交额": [9.0, 18.0, 27.0],
        "历史累计净买额": [100.0, 102.0, 105.0],
        "持股市值": [1000.0, 1010.0, 1020.0],
    })
    fake = _FakeAK(stock_hsgt_hist_em=lambda symbol: frame)
    monkeypatch.setattr(ak_flows, "import_akshare", lambda: fake)

    out = ak_flows.get_fund_flows("southbound", "2026-12-01")
    assert "南向资金" in out
    assert "2026-12-01" in out
    assert "2026-12-10" not in out
    assert "Net buy" in out


@pytest.mark.unit
@pytest.mark.parametrize("ticker", ["AAPL", "^GSPC"])
def test_non_a_share_and_non_hk_tickers_defer_to_the_next_vendor(ticker):
    with pytest.raises(VendorNotConfiguredError):
        ak_fund.get_balance_sheet(ticker, "quarterly", "2024-08-01")


@pytest.mark.unit
def test_hk_statements_apply_a_conservative_publication_lag(monkeypatch):
    frame = pd.DataFrame({
        "报告期": ["2025-12-31", "2024-12-31"],
        "项目名称": ["资产总计", "资产总计"],
        "金额": [100.0, 90.0],
    })
    fake = _FakeAK(stock_financial_hk_report_em=lambda **kwargs: frame)
    monkeypatch.setattr(ak_fund, "import_akshare", lambda: fake)

    live = ak_fund.get_balance_sheet("0700.HK", "annual", "2026-12-10")
    assert "2025-12-31" in live
    assert "Total Assets" in live

    historical = ak_fund.get_balance_sheet("0700.HK", "annual", "2025-06-01")
    # 2025 年报在 2025-06-01 时尚未披露（报告期 + 120 天），只保留 2024 年报。
    assert "2025-12-31" not in historical
    assert "2024-12-31" in historical


@pytest.mark.unit
def test_hk_overview_uses_the_hk_profile_and_indicators(monkeypatch):
    profile = pd.DataFrame([{"公司名称": "腾讯控股有限公司", "所属行业": "软件服务"}])
    indicators = pd.DataFrame({"指标": ["营业额"], "2025": ["7436亿"]})
    fake = _FakeAK(
        stock_hk_company_profile_em=lambda symbol: profile,
        stock_hk_financial_indicator_em=lambda symbol: indicators,
    )
    monkeypatch.setattr(ak_fund, "import_akshare", lambda: fake)

    out = ak_fund.get_fundamentals("0700.HK", datetime.date.today().isoformat())
    assert "腾讯控股" in out
    assert "Latest financial indicators" in out


@pytest.mark.unit
def test_a_live_a_share_overview_lists_the_profile_and_key_indicators(monkeypatch):
    profile = pd.DataFrame({
        "item": ["股票代码", "股票简称", "行业", "总市值"],
        "value": ["600519", "贵州茅台", "白酒", 1.9e12],
    })
    abstract = pd.DataFrame({
        "选项": ["常用", "常用", "常用"],
        "指标": ["营业总收入", "归母净利润", "每股收益"],
        "20240930": ["1200亿", "600亿", "48.5"],
        "20240630": ["800亿", "420亿", "33.4"],
    })
    fake = _FakeAK(
        stock_individual_info_em=lambda symbol: profile,
        stock_financial_abstract=lambda symbol: abstract,
    )
    monkeypatch.setattr(ak_fund, "import_akshare", lambda: fake)

    out = ak_fund.get_fundamentals("600519.SS", datetime.date.today().isoformat())

    assert "贵州茅台" in out
    assert "营业总收入" in out
    assert "1,900,000,000,000" in out


@pytest.mark.unit
def test_china_macro_respects_the_run_date_and_the_publication_lag(monkeypatch):
    frame = pd.DataFrame({
        "月份": ["2024年10月份", "2024年09月份", "2024年08月份"],
        "全国-当月": [100.3, 100.4, 100.5],
        "全国-同比增长": [0.3, 0.4, 0.5],
    })
    fake = _FakeAK(macro_china_cpi=lambda: frame)
    monkeypatch.setattr(ak_macro, "import_akshare", lambda: fake)

    out = ak_macro.get_macro_indicators("cn_cpi", "2024-10-15")

    # October had not ended; September's value is published about 25 days after
    # the month closes; only August was public on 2024-10-15.
    assert "2024年08月份" in out
    assert "2024年09月份" not in out
    assert "2024年10月份" not in out


@pytest.mark.unit
def test_a_us_macro_alias_is_left_to_fred():
    with pytest.raises(VendorNotConfiguredError):
        ak_macro.get_macro_indicators("cpi", "2024-10-15")


@pytest.mark.unit
def test_the_long_unemployment_feed_is_pivoted_to_one_column_per_series(monkeypatch):
    frame = pd.DataFrame({
        "date": ["202409", "202409", "202410", "202410"],
        "item": [
            "全国城镇调查失业率 ",
            "全国城镇25—59岁劳动力失业率 ",
            "全国城镇调查失业率 ",
            "全国城镇25—59岁劳动力失业率 ",
        ],
        "value": ["5.1", "4.0", "5.0", "3.9"],
    })
    fake = _FakeAK(macro_china_urban_unemployment=lambda: frame)
    monkeypatch.setattr(ak_macro, "import_akshare", lambda: fake)

    out = ak_macro.get_macro_indicators("cn_unemployment", "2024-11-15")

    assert "全国城镇调查失业率" in out
    assert "全国城镇25—59岁劳动力失业率" in out
    assert "5.1" in out
    assert "3.9" not in out


@pytest.mark.unit
def test_akshare_is_registered_for_statements_and_macro():
    for method in (
        "get_fundamentals",
        "get_balance_sheet",
        "get_cashflow",
        "get_income_statement",
        "get_macro_indicators",
    ):
        assert "akshare" in VENDOR_METHODS[method]


@pytest.mark.unit
def test_a_missing_akshare_install_reports_itself_as_not_configured(monkeypatch):
    real_import = builtins.__import__

    def _refuse(name, *args, **kwargs):
        if name == "akshare":
            raise ImportError("akshare is not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _refuse)
    with pytest.raises(VendorNotConfiguredError):
        ak_common.import_akshare()
