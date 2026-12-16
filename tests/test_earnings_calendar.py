"""Baidu earnings calendar: A-share/HK/US report dates with a point-in-time cap."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tradingagents.dataflows.errors import NoMarketDataError
from tradingagents.dataflows.vendors import baidu


def _row(code, day, market="us", event="发布季度财报", time_text="盘后"):
    return {
        "code": code,
        "date": day,
        "market": market,
        "exchange": market.upper(),
        "reportType": event,
        "time": time_text,
    }


@pytest.fixture(autouse=True)
def _no_network(tmp_path, monkeypatch):
    monkeypatch.setattr(baidu, "get_config", lambda: {"data_cache_dir": str(tmp_path)})


@pytest.mark.unit
@pytest.mark.parametrize("ticker, expected", [
    ("600519.SS", ("600519", "ab")),
    ("000001.SZ", ("000001", "ab")),
    ("0700.HK", ("00700", "hk")),
    ("AAPL", ("AAPL", "us")),
])
def test_ticker_identity(ticker, expected):
    assert baidu._identity(ticker) == expected


@pytest.mark.unit
def test_an_index_has_no_earnings_calendar():
    assert baidu._identity("^GSPC") is None
    with pytest.raises(NoMarketDataError, match="no earnings calendar"):
        baidu.get_earnings_calendar("^GSPC", date.today().isoformat())


@pytest.mark.unit
def test_a_live_run_sees_the_upcoming_report(monkeypatch):
    today = date.today()
    seen = _row("AAPL", (today + timedelta(days=5)).isoformat())
    other = _row("MSFT", (today + timedelta(days=5)).isoformat())

    def _page(start, end, market, page):
        return ([seen, other] if page == 0 else []), 2

    monkeypatch.setattr(baidu, "_fetch_page", _page)

    out = baidu.get_earnings_calendar("AAPL", today.isoformat(), 7, 30)

    assert seen["date"] in out
    assert "发布季度财报" in out
    assert "MSFT" not in out
    assert "Point-in-time" not in out


@pytest.mark.unit
def test_a_historical_run_does_not_see_dates_after_the_analysis_date(monkeypatch):
    as_of = (date.today() - timedelta(days=30)).isoformat()
    as_of_day = date.fromisoformat(as_of)
    past = _row("AAPL", (as_of_day - timedelta(days=2)).isoformat())
    future = _row("AAPL", (as_of_day + timedelta(days=5)).isoformat())

    def _page(start, end, market, page):
        # The fake returns both rows even though the requested window ends at as_of;
        # the vendor must still withhold the later date.
        return ([past, future] if page == 0 else []), 2

    monkeypatch.setattr(baidu, "_fetch_page", _page)

    out = baidu.get_earnings_calendar("AAPL", as_of, 7, 30)

    assert past["date"] in out
    assert future["date"] not in out
    assert "Point-in-time" in out and "withheld" in out


@pytest.mark.unit
def test_a_missing_calendar_entry_is_reported_as_such(monkeypatch):
    monkeypatch.setattr(baidu, "_fetch_page", lambda start, end, market, page: ([], 0))

    out = baidu.get_earnings_calendar("AAPL", date.today().isoformat(), 7, 30)

    assert "No earnings events for AAPL" in out


@pytest.mark.unit
def test_a_multi_page_window_reads_every_page(monkeypatch):
    today = date.today().isoformat()
    pages = []

    def _page(start, end, market, page):
        pages.append(page)
        return ([_row("AAPL", today)] if page == 0 else []), 150

    monkeypatch.setattr(baidu, "_fetch_page", _page)

    rows, complete = baidu._fetch_range(today, today, "us")

    assert pages == [0, 1]
    assert complete
    assert rows and rows[0]["code"] == "AAPL"


@pytest.mark.unit
def test_a_complete_window_is_cached(monkeypatch, tmp_path):
    today = date.today().isoformat()
    calls = []

    def _page(start, end, market, page):
        calls.append(page)
        return ([_row("AAPL", today)] if page == 0 else []), 1

    monkeypatch.setattr(baidu, "_fetch_page", _page)

    baidu._cached_range(today, today, "us")
    baidu._cached_range(today, today, "us")

    # One page for the first call; the second call is served from disk.
    assert calls == [0]
    assert (tmp_path / "baidu_calendar" / f"calendar_us_{today}_{today}.json").exists()
