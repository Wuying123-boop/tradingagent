"""Historical global-news archives: GDELT (no key) and NewsAPI (optional key)."""

from __future__ import annotations

import pytest
import requests

from tradingagents.agents import tools
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)
from tradingagents.dataflows.vendors import gdelt, newsapi


class _Response:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.headers = {"Content-Type": "application/json"}

    def raise_for_status(self):
        if self.status_code >= 400:
            error = requests.HTTPError(f"HTTP {self.status_code}")
            error.response = self
            raise error

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(gdelt, "_throttle", lambda: None)
    monkeypatch.setattr(gdelt, "get_config", lambda: {
        "global_news_queries": ["Federal Reserve", "inflation"],
        "global_news_lookback_days": 7,
        "global_news_article_limit": 10,
    })
    monkeypatch.setattr(newsapi, "get_config", lambda: {
        "global_news_queries": ["Federal Reserve", "inflation"],
        "global_news_lookback_days": 7,
        "global_news_article_limit": 10,
    })


@pytest.mark.unit
def test_gdelt_keeps_only_articles_inside_the_window(monkeypatch):
    seen = {}

    def _get(url, params=None, timeout=None):
        seen.update(params or {})
        return _Response({"articles": [
            {"title": "Fed holds rates", "url": "https://a/1", "seendate": "20261205T120000Z",
             "domain": "a.example", "sourcecountry": "United States"},
            {"title": "After the window", "url": "https://a/2", "seendate": "20261208T120000Z"},
            {"title": "Before the window", "url": "https://a/3", "seendate": "20261101T120000Z"},
            {"title": "Fed holds rates", "url": "https://a/1", "seendate": "20261205T120000Z"},
        ]})

    monkeypatch.setattr(gdelt.requests, "get", _get)

    out = gdelt.get_global_news_archive("2026-12-07", 7, 10)

    assert "Fed holds rates" in out and "2026-12-05 12:00 UTC" in out
    assert "After the window" not in out
    assert "Before the window" not in out
    assert seen["startdatetime"] == "20261130000000"
    assert seen["enddatetime"] == "20261207235959"


@pytest.mark.unit
def test_gdelt_before_its_archive_starts_is_no_data_without_a_request(monkeypatch):
    monkeypatch.setattr(
        gdelt.requests, "get",
        lambda *args, **kwargs: pytest.fail("must not request a pre-2017 window"),
    )
    with pytest.raises(NoMarketDataError, match="2017-01-01"):
        gdelt.get_global_news_archive("2016-12-31", 7, 10)


@pytest.mark.unit
def test_gdelt_rate_limit_is_reported_as_unavailable(monkeypatch):
    monkeypatch.setattr(gdelt.requests, "get", lambda *args, **kwargs: _Response({}, 429))
    with pytest.raises(VendorUnavailableError, match="429"):
        gdelt.get_global_news_archive("2026-12-07", 7, 10)


@pytest.mark.unit
def test_gdelt_empty_result_is_no_data(monkeypatch):
    monkeypatch.setattr(
        gdelt.requests, "get", lambda *args, **kwargs: _Response({"articles": []})
    )
    with pytest.raises(NoMarketDataError, match="no articles"):
        gdelt.get_global_news_archive("2026-12-07", 7, 10)


@pytest.mark.unit
def test_newsapi_requires_a_key(monkeypatch):
    monkeypatch.delenv(newsapi._API_KEY_ENV, raising=False)
    with pytest.raises(VendorNotConfiguredError, match=newsapi._API_KEY_ENV):
        newsapi.get_global_news_archive("2026-12-07", 7, 10)


@pytest.mark.unit
def test_newsapi_keeps_only_articles_inside_the_window(monkeypatch):
    monkeypatch.setenv(newsapi._API_KEY_ENV, "test-key")
    seen = {}

    def _get(url, params=None, headers=None, timeout=None):
        seen["headers"] = headers
        seen["params"] = params
        return _Response({"status": "ok", "articles": [
            {"title": "Fed decision", "url": "https://b/1",
             "publishedAt": "2026-12-05T12:00:00Z", "source": {"name": "Example"}},
            {"title": "Too late", "url": "https://b/2",
             "publishedAt": "2026-12-08T12:00:00Z", "source": {"name": "Example"}},
        ]})

    monkeypatch.setattr(newsapi.requests, "get", _get)

    out = newsapi.get_global_news_archive("2026-12-07", 7, 10)

    assert "Fed decision" in out and "Example" in out
    assert "Too late" not in out
    assert seen["headers"] == {"X-Api-Key": "test-key"}
    assert seen["params"]["from"] == "2026-11-30"


@pytest.mark.unit
def test_newsapi_parameter_error_is_reported_as_no_data(monkeypatch):
    monkeypatch.setenv(newsapi._API_KEY_ENV, "test-key")
    monkeypatch.setattr(
        newsapi.requests, "get",
        lambda *args, **kwargs: _Response({
            "status": "error",
            "code": "parameterInvalid",
            "message": "The from parameter is too old.",
        }),
    )
    with pytest.raises(NoMarketDataError, match="too old"):
        newsapi.get_global_news_archive("2024-01-01", 7, 10)


@pytest.mark.unit
def test_newsapi_rate_limit_is_reported_as_unavailable(monkeypatch):
    monkeypatch.setenv(newsapi._API_KEY_ENV, "test-key")
    monkeypatch.setattr(
        newsapi.requests, "get",
        lambda *args, **kwargs: _Response({
            "status": "error", "code": "rateLimited", "message": "too many requests",
        }),
    )
    with pytest.raises(VendorUnavailableError, match="too many"):
        newsapi.get_global_news_archive("2026-12-07", 7, 10)


@pytest.mark.unit
def test_a_historical_run_routes_global_news_to_the_archive(monkeypatch):
    calls = []
    monkeypatch.setattr(tools, "is_historical", lambda day: True)
    monkeypatch.setattr(
        tools, "route_to_vendor",
        lambda method, *args: calls.append((method, args)) or "ok",
    )

    out = tools.get_global_news.func("2026-12-07", 7, 5)

    assert out == "ok"
    assert calls == [("get_global_news_archive", ("2026-12-07", 7, 5))]


@pytest.mark.unit
def test_a_live_run_routes_global_news_to_the_live_sources(monkeypatch):
    calls = []
    monkeypatch.setattr(tools, "is_historical", lambda day: False)
    monkeypatch.setattr(
        tools, "route_to_vendor",
        lambda method, *args: calls.append((method, args)) or "ok",
    )

    tools.get_global_news.func("2026-12-10", 7, 5)

    assert calls == [("get_global_news", ("2026-12-10", 7, 5))]
