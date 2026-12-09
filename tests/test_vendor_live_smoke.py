"""Live smoke test of the domestic vendors against their real endpoints.

Excluded from the default suite (``-m "not integration"``); run it explicitly
when checking that the endpoints still answer from this network:

    .venv\\Scripts\\python -m pytest -m integration tests/test_vendor_live_smoke.py -q

A vendor that is throttling this IP right now is skipped with the reason rather
than failed: the run-time behaviour for that case (fall back to the next
vendor) is covered by the offline tests.
"""

from __future__ import annotations

import datetime

import pytest

from tradingagents.dataflows.config import set_config
from tradingagents.dataflows.errors import VendorError
from tradingagents.dataflows.vendors.eastmoney import (
    get_global_news as eastmoney_global_news,
    get_indicators as eastmoney_indicators,
    get_stock_data as eastmoney_stock_data,
)
from tradingagents.dataflows.vendors.sina import get_news as sina_news
from tradingagents.dataflows.vendors.tencent import (
    get_stock_data as tencent_stock_data,
)


@pytest.fixture()
def domestic(tmp_path):
    set_config({
        "data_cache_dir": str(tmp_path),
        "data_vendors": {"core_stock_apis": "eastmoney,tencent"},
    })
    today = datetime.date.today()
    return today.isoformat(), (today - datetime.timedelta(days=7)).isoformat()


def _call_or_skip(call, *args):
    try:
        return call(*args)
    except VendorError as exc:
        pytest.skip(f"vendor unavailable right now: {exc}")


@pytest.mark.integration
def test_an_a_share_window_comes_back_as_prices(domestic):
    today, start = domestic
    text = _call_or_skip(eastmoney_stock_data, "600519.SS", start, today)
    assert "# Stock data for 600519.SS" in text
    assert "Date,Open,High,Low,Close,Volume" in text


@pytest.mark.integration
def test_an_a_share_indicator_comes_back(domestic):
    today, _start = domestic
    text = _call_or_skip(eastmoney_indicators, "600519.SS", "rsi", today, 10)
    assert "## rsi values from" in text


@pytest.mark.integration
def test_tencent_serves_an_a_share_window(domestic):
    today, start = domestic
    text = tencent_stock_data("600519.SS", start, today)
    assert "# Stock data for 600519.SS" in text
    assert "2026-" in text


@pytest.mark.integration
def test_tencent_serves_a_hong_kong_window(domestic):
    today, start = domestic
    text = tencent_stock_data("0700.HK", start, today)
    assert "# Stock data for 0700.HK" in text


@pytest.mark.integration
def test_a_share_news_comes_back(domestic):
    today, start = domestic
    text = _call_or_skip(sina_news, "600519.SS", start, today)
    assert "## 600519.SS News" in text or "unavailable" in text


@pytest.mark.integration
def test_global_fast_news_comes_back(domestic):
    today, _start = domestic
    text = _call_or_skip(eastmoney_global_news, today, 2, 5)
    assert "## Global Market News" in text or "unavailable" in text


@pytest.mark.integration
def test_a_us_symbol_is_served_by_eastmoney(domestic):
    today, start = domestic
    text = _call_or_skip(eastmoney_stock_data, "NVDA", start, today)
    assert "# Stock data for NVDA" in text
