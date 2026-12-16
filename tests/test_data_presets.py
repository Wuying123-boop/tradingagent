"""Named data presets: what ``cn`` fills, and what it must not overwrite."""

from __future__ import annotations

import copy

import pytest

from tradingagents.dataflows.presets import (
    DATA_PRESET_CHOICES,
    DATA_PRESET_LABELS,
    DATA_PRESETS,
    apply_data_preset,
)
from tradingagents.default_config import (
    DEFAULT_CONFIG,
    DEFAULT_GLOBAL_NEWS_QUERIES,
    STOCK_DATA_VENDORS,
    build_default_config,
)


def _config(preset, **vendors):
    config = copy.deepcopy(DEFAULT_CONFIG)
    config["data_preset"] = preset
    for category in config["data_vendors"]:
        config["data_vendors"][category] = "default"
    config["data_vendors"].update(vendors)
    return config


@pytest.mark.unit
def test_the_cn_preset_points_the_core_categories_at_domestic_vendors():
    config = apply_data_preset(_config("cn"))
    assert config["data_vendors"]["core_stock_apis"] == "tencent,eastmoney,sina,yfinance"
    assert config["data_vendors"]["technical_indicators"] == "tencent,eastmoney,sina,yfinance"
    assert config["data_vendors"]["fundamental_data"] == "akshare,sec_edgar,yfinance"
    assert config["data_vendors"]["news_data"] == "sina,akshare,sec_edgar,yfinance"
    assert config["data_vendors"]["news_archive"] == "gdelt,newsapi"
    assert config["data_vendors"]["macro_data"] == "akshare,fred"
    assert config["data_vendors"]["earnings_calendar"] == "eastmoney,baidu"
    assert config["tool_vendors"]["get_global_news_archive"] == "gdelt,newsapi"
    assert config["global_news_queries"][0].startswith("中国")


@pytest.mark.unit
def test_an_explicit_category_choice_beats_the_preset():
    config = apply_data_preset(_config("cn", news_data="yfinance"))
    assert config["data_vendors"]["news_data"] == "yfinance"
    assert config["data_vendors"]["core_stock_apis"] == "tencent,eastmoney,sina,yfinance"


@pytest.mark.unit
def test_a_global_preset_changes_nothing():
    before = copy.deepcopy(_config("global"))
    assert apply_data_preset(before) == _config("global")


@pytest.mark.unit
def test_an_unknown_preset_fails_loudly():
    with pytest.raises(ValueError, match="Unknown data_preset"):
        apply_data_preset(_config("mars"))


@pytest.mark.unit
def test_custom_news_queries_are_not_replaced():
    config = _config("cn")
    config["global_news_queries"] = ["my own query"]
    apply_data_preset(config)
    assert config["global_news_queries"] == ["my own query"]


@pytest.mark.unit
def test_applying_a_preset_never_mutates_the_process_defaults():
    original = copy.deepcopy(DEFAULT_CONFIG["data_vendors"])
    apply_data_preset(_config("cn"))
    assert DEFAULT_CONFIG["data_vendors"] == original
    assert DEFAULT_CONFIG["data_preset"] is None


@pytest.mark.unit
def test_the_environment_preset_expands_the_stock_defaults(monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_DATA_PRESET", "cn")
    config = build_default_config()
    assert config["data_preset"] == "cn"
    assert config["data_vendors"]["core_stock_apis"] == "tencent,eastmoney,sina,yfinance"
    assert config["data_vendors"]["news_data"].startswith("sina")
    assert config["global_news_queries"][0].startswith("中国")


@pytest.mark.unit
def test_no_environment_preset_keeps_the_stock_defaults(monkeypatch):
    monkeypatch.delenv("TRADINGAGENTS_DATA_PRESET", raising=False)
    config = build_default_config()
    assert config["data_preset"] is None
    assert config["data_vendors"] == STOCK_DATA_VENDORS
    assert config["global_news_queries"] == list(DEFAULT_GLOBAL_NEWS_QUERIES)


@pytest.mark.unit
def test_apply_env_data_preset_ignores_global(monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_DATA_PRESET", "global")
    config = build_default_config()
    assert config["data_vendors"] == STOCK_DATA_VENDORS


@pytest.mark.unit
def test_the_choices_offer_a_follow_the_default_option():
    values = [value for value, _label in DATA_PRESET_CHOICES]
    assert values == ["", "global", "cn"]
    assert set(DATA_PRESET_LABELS) == {"global", "cn"}
    assert set(DATA_PRESETS) == {"global", "cn"}
