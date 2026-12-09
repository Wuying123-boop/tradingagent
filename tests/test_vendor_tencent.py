"""The Tencent vendor: A-share/Hong Kong history as the second domestic source."""

from __future__ import annotations

import pandas as pd
import pytest

import tradingagents.dataflows.vendors.tencent.market as tx_market
from tradingagents.dataflows.errors import NoMarketDataError, VendorNotConfiguredError


def _rows(count: int = 3) -> list[list]:
    return [
        ["2026-01-02", "10.0", "11.0", "12.0", "9.0", "1000.0"],
        ["2026-01-05", "11.0", "12.0", "13.0", "10.0", "2000.0"],
        ["2026-01-06", "12.0", "13.0", "14.0", "11.0", "2500.0"],
    ][:count]


@pytest.mark.unit
def test_chinese_listings_map_to_the_tencent_symbol():
    assert tx_market.tencent_symbol("600519.SS") == "sh600519"
    assert tx_market.tencent_symbol("000001.SZ") == "sz000001"
    assert tx_market.tencent_symbol("0700.HK") == "hk00700"


@pytest.mark.unit
def test_us_listings_are_not_configured_here():
    with pytest.raises(VendorNotConfiguredError):
        tx_market.tencent_symbol("NVDA")


@pytest.mark.unit
def test_rows_are_parsed_into_the_shared_frame_shape():
    frame = tx_market._parse_rows(_rows())
    assert list(frame.columns) == ["Date", "Open", "High", "Low", "Close", "Volume"]
    first = frame.iloc[0]
    assert (first["Open"], first["High"], first["Low"], first["Close"]) == (10, 12, 9, 11)


@pytest.mark.unit
def test_a_share_volume_is_converted_to_shares():
    assert tx_market._volume_multiplier("600519.SS") == 100.0
    assert tx_market._volume_multiplier("0700.HK") == 1.0


@pytest.mark.unit
def test_a_requested_window_is_formatted_and_cut(monkeypatch):
    monkeypatch.setattr(tx_market, "_fetch_rows", lambda symbol, start=None, end=None: _rows())

    text = tx_market.get_stock_data("600519.SS", "2026-01-02", "2026-01-05")

    assert "# Stock data for 600519.SS from 2026-01-02 to 2026-01-05" in text
    assert "前复权" in text
    assert "2026-01-06" not in text
    assert "200000" in text      # 2000 lots -> shares


@pytest.mark.unit
def test_an_empty_window_is_no_data(monkeypatch):
    monkeypatch.setattr(tx_market, "_fetch_rows", lambda *args, **kwargs: [])
    with pytest.raises(NoMarketDataError):
        tx_market.get_stock_data("600519.SS", "2026-01-02", "2026-01-05")


@pytest.mark.unit
def test_the_frame_is_cached_between_calls(tmp_path, monkeypatch):
    calls = []

    def _fetch(symbol, start=None, end=None):
        calls.append(1)
        return _rows()

    monkeypatch.setattr(tx_market, "get_config", lambda: {"data_cache_dir": str(tmp_path)})
    monkeypatch.setattr(tx_market, "_fetch_rows", _fetch)

    first = tx_market.load_ohlcv_frame("600519.SS", "2026-01-05")
    second = tx_market.load_ohlcv_frame("600519.SS", "2026-01-05")

    assert calls == [1]
    assert list(first.columns) == list(second.columns)
    assert (tmp_path / "600519.SS-TX-data.csv").is_file()


@pytest.mark.unit
def test_rows_after_the_analysis_date_never_reach_the_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(tx_market, "get_config", lambda: {"data_cache_dir": str(tmp_path)})
    monkeypatch.setattr(tx_market, "_fetch_rows", lambda *args, **kwargs: _rows())

    frame = tx_market.load_ohlcv_frame("600519.SS", "2026-01-05")

    assert pd.to_datetime(frame["Date"]).max() == pd.Timestamp("2026-01-05")


@pytest.mark.unit
def test_an_indicator_report_is_rendered_from_tencent_prices(monkeypatch):
    frame = pd.DataFrame({
        "Date": pd.bdate_range("2026-01-02", periods=40),
        "Open": [10 + i * 0.1 for i in range(40)],
        "High": [11 + i * 0.1 for i in range(40)],
        "Low": [9 + i * 0.1 for i in range(40)],
        "Close": [10.5 + i * 0.1 for i in range(40)],
        "Volume": [1000 + i for i in range(40)],
    })
    monkeypatch.setattr(tx_market, "load_ohlcv_frame", lambda *args, **kwargs: frame)

    text = tx_market.get_indicators("600519.SS", "rsi", "2026-02-25", 10)

    assert "## rsi values from 2026-02-15 to 2026-02-25:" in text
