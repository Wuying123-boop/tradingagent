"""The AKShare news vendor: window filtering, symbol mapping and fallbacks.

No network and no AKShare install is required: the module's lazy import is
replaced with a stub, so these tests pin the market-to-code mapping, the
point-in-time window and the "not an absence" coverage placeholder.
"""

from __future__ import annotations

import pandas as pd
import pytest

import tradingagents.dataflows.vendors.akshare.news as ak_news
from tradingagents.dataflows.errors import NoMarketDataError
from tradingagents.dataflows.router import VENDOR_METHODS


class _FakeAK:
    """Stands in for the imported ``akshare`` module."""

    def __init__(self, **functions):
        self.__dict__.update(functions)


def _frame(*rows):
    defaults = [
        {
            "关键词": "600519",
            "新闻标题": "茅台发布公告",
            "新闻内容": "公司发布2026年度经营数据",
            "发布时间": "2026-12-03 11:12:12",
            "文章来源": "财闻",
            "新闻链接": "http://example.com/a",
        },
        {
            "关键词": "600519",
            "新闻标题": "旧闻",
            "新闻内容": "很久以前",
            "发布时间": "2026-11-01 09:00:00",
            "文章来源": "东方财富",
            "新闻链接": "http://example.com/b",
        },
    ]
    return pd.DataFrame(list(rows) or defaults)


@pytest.fixture(autouse=True)
def _news_limit(monkeypatch):
    monkeypatch.setattr(ak_news, "get_config", lambda: {"news_article_limit": 20})


@pytest.mark.unit
def test_only_articles_inside_the_window_are_formatted(monkeypatch):
    fake = _FakeAK(stock_news_em=lambda symbol: _frame())
    monkeypatch.setattr(ak_news, "import_akshare", lambda: fake)

    out = ak_news.get_news("600519.SS", "2026-12-01", "2026-12-05")

    assert "## 600519.SS News, from 2026-12-01 to 2026-12-05:" in out
    assert "茅台发布公告" in out
    assert "旧闻" not in out
    assert "Published: 2026-12-03 11:12" in out
    assert "Link: http://example.com/a" in out
    assert "(source: 财闻)" in out


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ticker", "wanted"),
    [
        ("600519.SS", "600519"),   # A-share: six-digit code
        ("0700.HK", "00700"),      # Hong Kong: five-digit code
        ("AAPL", "AAPL"),          # US: the ticker as-is
    ],
)
def test_the_news_search_uses_each_markets_code(monkeypatch, ticker, wanted):
    seen = {}

    def _stock_news_em(symbol):
        seen["symbol"] = symbol
        return _frame()

    monkeypatch.setattr(ak_news, "import_akshare", lambda: _FakeAK(stock_news_em=_stock_news_em))

    ak_news.get_news(ticker, "2026-12-01", "2026-12-05")

    assert seen["symbol"] == wanted


@pytest.mark.unit
def test_an_empty_feed_is_no_data(monkeypatch):
    fake = _FakeAK(stock_news_em=lambda symbol: pd.DataFrame())
    monkeypatch.setattr(ak_news, "import_akshare", lambda: fake)

    with pytest.raises(NoMarketDataError):
        ak_news.get_news("600519.SS", "2026-12-01", "2026-12-05")


@pytest.mark.unit
def test_a_window_the_feed_cannot_reach_is_not_an_absence(monkeypatch):
    # The feed only serves its newest page, so a window wholly before that page
    # was never observed: reporting it as empty would claim an absence.
    frame = _frame()[_frame()["发布时间"] == "2026-12-03 11:12:12"]
    fake = _FakeAK(stock_news_em=lambda symbol: frame)
    monkeypatch.setattr(ak_news, "import_akshare", lambda: fake)

    out = ak_news.get_news("600519.SS", "2026-10-01", "2026-10-31")

    assert out.startswith("<Eastmoney news search unavailable for 2026-10-01..2026-10-31")
    assert "not an absence of news" in out


@pytest.mark.unit
def test_a_partly_observed_window_serves_what_it_has(monkeypatch):
    # The requested window starts before the feed's coverage, but the items it
    # does return fall inside the window, so they are served rather than replaced
    # by a coverage placeholder.
    frame = _frame()[_frame()["发布时间"] == "2026-12-03 11:12:12"]
    fake = _FakeAK(stock_news_em=lambda symbol: frame)
    monkeypatch.setattr(ak_news, "import_akshare", lambda: fake)

    out = ak_news.get_news("600519.SS", "2026-11-01", "2026-12-05")

    assert out.startswith("## 600519.SS News, from 2026-11-01 to 2026-12-05:")
    assert "茅台发布公告" in out


@pytest.mark.unit
def test_an_empty_but_observed_window_says_no_news(monkeypatch):
    fake = _FakeAK(stock_news_em=lambda symbol: _frame())
    monkeypatch.setattr(ak_news, "import_akshare", lambda: fake)

    # The feed reaches back past the window's start, so an empty result here is
    # a real absence, not a feed that cannot observe the window.
    out = ak_news.get_news("600519.SS", "2026-11-20", "2026-11-25")

    assert out == "No news found for 600519.SS between 2026-11-20 and 2026-11-25"


@pytest.mark.unit
def test_the_router_registers_akshare_for_stock_news():
    assert "akshare" in VENDOR_METHODS["get_news"]
