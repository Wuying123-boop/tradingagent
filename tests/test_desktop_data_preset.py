"""The data-source preset as the desktop form applies it."""

from __future__ import annotations

import pytest

from desktop.run_settings import RunSettings
from tradingagents.default_config import DEFAULT_GLOBAL_NEWS_QUERIES, STOCK_DATA_VENDORS


def _settings(**advanced) -> RunSettings:
    return RunSettings(
        ticker="NVDA",
        trade_date="2026-01-05",
        llm_provider="openai",
        quick_think_llm="q",
        deep_think_llm="d",
        advanced=advanced,
    )


@pytest.mark.unit
def test_the_cn_preset_reaches_the_run_config():
    config = _settings(data_preset="cn").build_config()

    assert config["data_vendors"]["core_stock_apis"] == "tencent,eastmoney,sina,yfinance"
    assert config["data_vendors"]["news_data"] == "sina,akshare,yfinance"
    assert config["global_news_queries"][0].startswith("中国")


@pytest.mark.unit
def test_an_explicit_category_choice_equal_to_the_stock_default_still_wins():
    """The form's choice is not "the default" even when the string is the same."""
    config = _settings(data_preset="cn", data_vendors={"news_data": "yfinance"}).build_config()

    assert config["data_vendors"]["news_data"] == "yfinance"
    assert config["data_vendors"]["core_stock_apis"] == "tencent,eastmoney,sina,yfinance"


@pytest.mark.unit
def test_the_global_preset_returns_the_stock_chains():
    config = _settings(data_preset="global").build_config()

    assert config["data_vendors"] == STOCK_DATA_VENDORS
    assert config["global_news_queries"] == list(DEFAULT_GLOBAL_NEWS_QUERIES)


@pytest.mark.unit
def test_no_preset_leaves_the_environment_alone():
    config = _settings().build_config()

    assert config["data_vendors"] == STOCK_DATA_VENDORS


@pytest.mark.unit
def test_an_unknown_preset_is_reported_before_the_run():
    problems = _settings(data_preset="mars").validate()

    assert any("数据源预设" in problem for problem in problems)


@pytest.mark.unit
def test_the_summary_names_the_preset():
    rows = dict(_settings(data_preset="cn").describe())
    assert rows["数据源预设"] == "中国大陆（东财 / 新浪 / AKShare）"

    rows = dict(_settings().describe())
    assert rows["数据源预设"] == "跟随默认"
