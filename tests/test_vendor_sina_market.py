"""The Sina price vendor: A-share OHLCV, explicitly unadjusted."""

from __future__ import annotations

import pytest

import tradingagents.dataflows.vendors.sina.market as sina_market
from tradingagents.dataflows.errors import VendorNotConfiguredError


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _rows():
    return [
        {
            "day": "2026-11-20", "open": "1450.89", "high": "1489.09",
            "low": "1423.90", "close": "1485.75", "volume": "6722940",
        },
        {
            "day": "2026-12-08", "open": "1470.00", "high": "1490.00",
            "low": "1460.00", "close": "1481.78", "volume": "3982832",
        },
    ]


@pytest.mark.unit
def test_stock_data_is_labelled_unadjusted(monkeypatch):
    monkeypatch.setattr(sina_market.requests, "get", lambda *a, **k: _Response(_rows()))
    monkeypatch.setattr(sina_market, "_bars_for", lambda start: 30)

    out = sina_market.get_stock_data("600519", "2026-11-20", "2026-12-08")

    assert "UNADJUSTED" in out
    assert "2026-12-08" in out
    assert "600519" in out


@pytest.mark.unit
@pytest.mark.parametrize("ticker", ["0700.HK", "AAPL"])
def test_non_a_share_tickers_defer_to_the_next_vendor(ticker):
    with pytest.raises(VendorNotConfiguredError):
        sina_market.get_stock_data(ticker, "2026-11-20", "2026-12-08")


@pytest.mark.unit
def test_an_empty_payload_is_reported_as_unavailable(monkeypatch):
    monkeypatch.setattr(sina_market.requests, "get", lambda *a, **k: _Response(None))

    from tradingagents.dataflows.errors import VendorUnavailableError

    with pytest.raises(VendorUnavailableError):
        sina_market.get_stock_data("600519", "2026-11-20", "2026-12-08")
