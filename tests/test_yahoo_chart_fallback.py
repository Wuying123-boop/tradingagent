"""The Yahoo chart-endpoint fallback used when yfinance is rate-limited."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

import tradingagents.dataflows.vendors.yahoo.common as yahoo_common
import tradingagents.dataflows.vendors.yahoo.market as yahoo_market
from tradingagents.dataflows.errors import VendorUnavailableError


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _payload():
    stamps = [
        int(datetime(2026, 12, 1).timestamp()),
        int(datetime(2026, 12, 2).timestamp()),
    ]
    return {"chart": {"result": [{
        "timestamp": stamps,
        "indicators": {
            "quote": [{
                "open": [100.0, 101.0],
                "high": [101.0, 102.0],
                "low": [99.0, 100.0],
                "close": [100.0, 101.0],
                "volume": [1000, 2000],
            }],
            "adjclose": [{"adjclose": [50.0, 50.5]}],
        },
    }]}}


@pytest.mark.unit
def test_chart_history_reads_the_chart_endpoint_and_applies_the_adjustment(monkeypatch):
    monkeypatch.setattr(yahoo_common.requests, "get", lambda *a, **k: _Response(_payload()))

    frame = yahoo_common.chart_history("AAPL", "2026-12-01", "2026-12-02")

    assert list(frame.columns) == ["Open", "High", "Low", "Close", "Volume", "Adj Close"]
    assert frame["Close"].tolist() == [50.0, 50.5]
    assert frame.index.name == "Date"


@pytest.mark.unit
def test_a_chart_response_without_results_is_no_data(monkeypatch):
    monkeypatch.setattr(
        yahoo_common.requests, "get", lambda *a, **k: _Response({"chart": {"result": None}})
    )

    assert yahoo_common.chart_history("NOPE", "2026-12-01", "2026-12-02") is None


@pytest.mark.unit
def test_the_online_loader_falls_back_when_yfinance_is_rate_limited(monkeypatch):
    def _rate_limited(_func):
        raise VendorUnavailableError("rate limited")

    monkeypatch.setattr(yahoo_market, "yf_retry", _rate_limited)
    monkeypatch.setattr(
        yahoo_market,
        "chart_history",
        lambda *a, **k: pd.DataFrame(
            {
                "Open": [100.0],
                "High": [101.0],
                "Low": [99.0],
                "Close": [100.0],
                "Volume": [1000],
            },
            index=pd.DatetimeIndex([pd.Timestamp("2026-12-08")], name="Date"),
        ),
    )

    out = yahoo_market.get_YFin_data_online("AAPL", "2026-12-01", "2026-12-08")

    assert "AAPL" in out
    assert "2026-12-08" in out
