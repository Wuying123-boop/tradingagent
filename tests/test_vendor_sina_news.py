"""The Sina vendor: per-stock news page parsing, windowing and failure modes.

No network: the page is a canned GBK response (the encoding the site uses), so
these tests pin the parse, the Beijing-time conversion and the router-facing
error types.
"""

from __future__ import annotations

import pytest
import pytz
import requests

import tradingagents.dataflows.vendors.sina.news as sina_news
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)


def _page(*items: tuple[str, str, str, str]) -> str:
    """A minimal page shaped like Sina's individual-stock news list."""
    rows = "".join(
        f"&nbsp;&nbsp;&nbsp;&nbsp;{date}&nbsp;{clock}&nbsp;&nbsp;"
        f"<a target='_blank' href='{link}'>{title}</a> <br>"
        for date, clock, link, title in items
    )
    return (
        "<html><head><title>贵州茅台(600519)个股资讯_新浪财经</title></head>"
        f'<body><div class="datelist"><ul>{rows}</ul></div></body></html>'
    )


@pytest.fixture()
def config(monkeypatch):
    monkeypatch.setattr(sina_news, "get_config", lambda: {"news_article_limit": 10})


@pytest.mark.unit
def test_a_chinese_listing_maps_to_the_page_symbol():
    assert sina_news._sina_symbol("600519.SS") == "sh600519"
    assert sina_news._sina_symbol("000001.SZ") == "sz000001"
    assert sina_news._sina_symbol("0700.HK") == "hk00700"


@pytest.mark.unit
def test_a_us_listing_is_not_configured_here():
    with pytest.raises(VendorNotConfiguredError):
        sina_news._sina_symbol("NVDA")


@pytest.mark.unit
def test_dated_entries_are_parsed_with_beijing_time_and_entities_decoded():
    page = _page(
        ("2026-11-05", "07:59", "https://example.com/1", "贵州茅台：融资买入 5.45&amp;亿元"),
        ("2026-11-04", "20:31", "https://example.com/2", "白酒板块观察"),
    )

    items = sina_news._parse_page(page)

    assert [item["title"] for item in items] == ["贵州茅台：融资买入 5.45&亿元", "白酒板块观察"]
    first = items[0]
    assert first["link"] == "https://example.com/1"
    assert first["pub_date"].strftime("%Y-%m-%d %H:%M") == "2026-11-05 07:59"
    # 07:59 Beijing is 23:59 UTC the day before.
    assert first["pub_date"].astimezone(pytz.UTC).strftime("%Y-%m-%d %H:%M") == "2026-11-04 23:59"


@pytest.mark.unit
def test_a_page_without_the_list_marker_parses_to_nothing():
    assert sina_news._parse_page("<html><body>blocked</body></html>") == []


@pytest.mark.unit
def test_the_transport_decodes_the_gbk_page(monkeypatch):
    html = _page(("2026-11-05", "07:59", "https://example.com/1", "贵州茅台"))

    class _Response:
        content = html.encode("gbk")

        def raise_for_status(self):
            pass

    monkeypatch.setattr(sina_news.requests, "get", lambda *a, **k: _Response())
    assert "贵州茅台" in sina_news._page_html("sh600519", 1)


@pytest.mark.unit
def test_a_request_failure_is_vendor_unavailable(monkeypatch):
    def _get(*args, **kwargs):
        raise requests.ConnectionError("reset")

    monkeypatch.setattr(sina_news.requests, "get", _get)
    with pytest.raises(VendorUnavailableError):
        sina_news._page_html("sh600519", 1)


@pytest.mark.unit
def test_news_in_the_window_is_formatted_with_dates_and_links(config, monkeypatch):
    monkeypatch.setattr(sina_news, "_page_html", lambda symbol, page: _page(
        ("2026-11-05", "07:59", "https://example.com/1", "贵州茅台：融资买入"),
        ("2026-11-04", "20:31", "https://example.com/2", "白酒板块"),
    ))

    text = sina_news.get_news("600519.SS", "2026-11-01", "2026-11-05")

    assert text.startswith("## 600519.SS News, from 2026-11-01 to 2026-11-05:")
    assert "### 贵州茅台：融资买入 (source: 新浪财经)" in text
    assert "Published: 2026-11-05 07:59" in text
    assert "Link: https://example.com/1" in text


@pytest.mark.unit
def test_pagination_walks_back_until_the_window_start(config, monkeypatch):
    pages = {
        1: _page(("2026-11-05", "07:59", "https://example.com/1", "第一页")),
        2: _page(("2026-10-25", "10:00", "https://example.com/2", "更早")),
    }
    calls = []

    def _page_html(symbol, page):
        calls.append(page)
        return pages.get(page, "")

    monkeypatch.setattr(sina_news, "_page_html", _page_html)

    text = sina_news.get_news("600519.SS", "2026-11-01", "2026-11-05")

    assert calls[:2] == [1, 2]
    assert "第一页" in text
    assert "更早" not in text      # outside the window
    assert calls[-1] == 2           # stopped once that page reached before the start


@pytest.mark.unit
def test_the_article_limit_is_respected(config, monkeypatch):
    monkeypatch.setattr(sina_news, "get_config", lambda: {"news_article_limit": 2})
    monkeypatch.setattr(sina_news, "_page_html", lambda symbol, page: _page(
        ("2026-11-05", "07:59", "https://example.com/1", "一"),
        ("2026-11-05", "07:58", "https://example.com/2", "二"),
        ("2026-11-05", "07:57", "https://example.com/3", "三"),
    ))

    text = sina_news.get_news("600519.SS", "2026-11-01", "2026-11-05")

    assert text.count("### ") == 2


@pytest.mark.unit
def test_an_empty_listing_is_no_data_for_the_router_to_fall_back_on(config, monkeypatch):
    monkeypatch.setattr(
        sina_news, "_page_html",
        lambda symbol, page: "<html><title>贵州茅台(600519)个股资讯</title></html>",
    )
    with pytest.raises(NoMarketDataError):
        sina_news.get_news("600519.SS", "2026-11-01", "2026-11-05")


@pytest.mark.unit
def test_an_unexpected_page_is_a_vendor_failure(config, monkeypatch):
    monkeypatch.setattr(sina_news, "_page_html", lambda symbol, page: "<html>blocked</html>")
    with pytest.raises(VendorUnavailableError):
        sina_news.get_news("600519.SS", "2026-11-01", "2026-11-05")


@pytest.mark.unit
def test_a_window_the_feed_cannot_reach_is_an_unavailable_placeholder(config, monkeypatch):
    # Only recent items are served; a window that ends before them must say the
    # feed cannot see it rather than claim the instrument had no news.
    monkeypatch.setattr(sina_news, "_page_html", lambda symbol, page: _page(
        ("2026-11-05", "07:59", "https://example.com/1", "只有最近的新闻"),
    ))

    text = sina_news.get_news("600519.SS", "2026-09-01", "2026-09-30")

    assert "unavailable" in text
    assert "not an absence" in text


@pytest.mark.unit
def test_a_beijing_local_window_keeps_overnight_and_pre_market_headlines(config, monkeypatch):
    """An A-share run dated today must read 00:00–08:00 Beijing, not the UTC day."""
    monkeypatch.setattr(sina_news, "_page_html", lambda symbol, page: _page(
        ("2026-11-06", "00:30", "https://example.com/next-day", "次日新闻"),
        ("2026-11-05", "07:59", "https://example.com/1", "早间新闻"),
        ("2026-11-05", "03:00", "https://example.com/2", "凌晨新闻"),
        ("2026-11-04", "22:00", "https://example.com/prev-day", "前一晚新闻"),
    ))

    text = sina_news.get_news("600519.SS", "2026-11-05", "2026-11-05")

    assert "早间新闻" in text
    assert "凌晨新闻" in text
    assert "次日新闻" not in text      # past the end date
    assert "前一晚新闻" not in text    # before the start date
