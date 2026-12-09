"""The OHLCV frame dispatcher: the configured chain, its order and its errors."""

from __future__ import annotations

import pandas as pd
import pytest

import tradingagents.dataflows.ohlcv as dispatch
from tradingagents.dataflows.config import set_config
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)


def _frame() -> pd.DataFrame:
    return pd.DataFrame({
        "Date": pd.to_datetime(["2026-01-02"]),
        "Open": [1.0], "High": [1.0], "Low": [1.0], "Close": [1.0], "Volume": [100],
    })


def _loaders(**overrides):
    base = {
        "eastmoney": lambda *args, **kwargs: _frame(),
        "yfinance": lambda *args, **kwargs: _frame(),
    }
    base.update(overrides)
    return lambda: base


@pytest.mark.unit
def test_the_frame_follows_the_configured_chain(monkeypatch):
    set_config({"data_vendors": {"core_stock_apis": "eastmoney,yfinance"}})
    calls = []

    def eastmoney(*args, **kwargs):
        calls.append("eastmoney")
        return _frame()

    monkeypatch.setattr(dispatch, "_frame_loaders", _loaders(eastmoney=eastmoney))

    frame = dispatch.load_ohlcv("600519.SS", "2026-01-02")

    assert calls == ["eastmoney"]
    assert len(frame) == 1


@pytest.mark.unit
def test_a_tool_level_choice_wins_over_the_category(monkeypatch):
    set_config({
        "data_vendors": {"core_stock_apis": "eastmoney"},
        "tool_vendors": {"get_stock_data": "yfinance"},
    })
    calls = []

    monkeypatch.setattr(dispatch, "_frame_loaders", _loaders(
        eastmoney=lambda *a, **k: calls.append("eastmoney") or _frame(),
        yfinance=lambda *a, **k: calls.append("yfinance") or _frame(),
    ))

    dispatch.load_ohlcv("NVDA", "2026-01-02")

    assert calls == ["yfinance"]


@pytest.mark.unit
def test_a_failing_primary_falls_back_within_the_chain(monkeypatch):
    set_config({"data_vendors": {"core_stock_apis": "eastmoney,yfinance"}})

    def broken(*args, **kwargs):
        raise VendorUnavailableError("down")

    monkeypatch.setattr(dispatch, "_frame_loaders", _loaders(eastmoney=broken))

    assert len(dispatch.load_ohlcv("NVDA", "2026-01-02")) == 1


@pytest.mark.unit
def test_a_chain_without_a_frame_loader_is_not_configured(monkeypatch):
    set_config({"data_vendors": {"core_stock_apis": "alpha_vantage"}})
    monkeypatch.setattr(dispatch, "_frame_loaders", _loaders())

    with pytest.raises(VendorNotConfiguredError):
        dispatch.load_ohlcv("NVDA", "2026-01-02")


@pytest.mark.unit
def test_when_every_vendor_fails_the_typed_error_survives(monkeypatch):
    set_config({"data_vendors": {"core_stock_apis": "eastmoney,yfinance"}})

    def no_data(*args, **kwargs):
        raise NoMarketDataError("NVDA")

    monkeypatch.setattr(dispatch, "_frame_loaders", _loaders(eastmoney=no_data, yfinance=no_data))

    with pytest.raises(NoMarketDataError):
        dispatch.load_ohlcv("NVDA", "2026-01-02")


@pytest.mark.unit
def test_an_unexpected_vendor_exception_becomes_unavailable(monkeypatch):
    set_config({"data_vendors": {"core_stock_apis": "eastmoney"}})

    def boom(*args, **kwargs):
        raise ValueError("bug")

    monkeypatch.setattr(dispatch, "_frame_loaders", _loaders(eastmoney=boom))

    with pytest.raises(VendorUnavailableError):
        dispatch.load_ohlcv("NVDA", "2026-01-02")
