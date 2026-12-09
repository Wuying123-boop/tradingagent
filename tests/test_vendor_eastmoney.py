"""The Eastmoney vendor: secid resolution, kline shaping, caching, formatting.

No network: the HTTP edge is monkeypatched with canned payloads, so these tests
pin the parsing, the look-ahead cutoff and the vendor's error taxonomy.
"""

from __future__ import annotations

import datetime

import pandas as pd
import pytest
import requests

import tradingagents.dataflows.vendors.eastmoney.common as em_common
import tradingagents.dataflows.vendors.eastmoney.market as em_market
import tradingagents.dataflows.vendors.eastmoney.secids as em_secids
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)

TODAY = datetime.date.today().isoformat()


@pytest.fixture(autouse=True)
def _fresh_cooldowns():
    """Each test starts and ends with no host on cooldown."""
    em_common.reset_cooldowns()
    yield
    em_common.reset_cooldowns()


def _cache(tmp_path):
    return lambda: {"data_cache_dir": str(tmp_path)}


# --- secids -----------------------------------------------------------------

@pytest.mark.unit
def test_chinese_listings_map_without_http(monkeypatch):
    def _fail(*args, **kwargs):
        raise AssertionError("a Chinese listing needs no quote lookup")

    monkeypatch.setattr(em_secids, "_listed", _fail)
    assert em_secids.secid_for("600519.SS") == "1.600519"
    assert em_secids.secid_for("000001.SZ") == "0.000001"
    assert em_secids.secid_for("0700.HK") == "116.00700"


@pytest.mark.unit
def test_a_us_symbol_probes_the_three_markets_and_caches(monkeypatch):
    calls = []

    def _listed(secid):
        calls.append(secid)
        return secid == "106.BRK"

    monkeypatch.setattr(em_secids, "_listed", _listed)

    assert em_secids.secid_for("BRK") == "106.BRK"
    assert em_secids.secid_for("BRK") == "106.BRK"   # served from the cache
    assert calls == ["105.BRK", "106.BRK"]


@pytest.mark.unit
def test_a_symbol_eastmoney_does_not_list_is_no_data(monkeypatch):
    monkeypatch.setattr(em_secids, "_listed", lambda secid: False)
    with pytest.raises(NoMarketDataError):
        em_secids.secid_for("NOPE")


@pytest.mark.unit
def test_an_unsupported_market_is_not_configured_here():
    with pytest.raises(VendorNotConfiguredError):
        em_secids.secid_for("^GSPC")
    with pytest.raises(VendorNotConfiguredError):
        em_secids.secid_for("GC=F")


# --- kline parsing ----------------------------------------------------------

@pytest.mark.unit
def test_a_kline_row_becomes_the_shared_frame_shape():
    # Eastmoney sends date, open, close, high, low, volume.
    frame = em_market._frame_from_klines(
        ["2026-01-02,10,11,12,9,1000", "2026-01-05,11,12,13,10,2000"]
    )
    assert list(frame.columns) == ["Date", "Open", "High", "Low", "Close", "Volume"]
    first = frame.iloc[0]
    assert (first["Open"], first["High"], first["Low"], first["Close"]) == (10, 12, 9, 11)
    assert first["Volume"] == 1000


@pytest.mark.unit
def test_a_share_volume_is_converted_from_lots_to_shares():
    assert em_market._volume_multiplier("600519.SS") == 100.0
    assert em_market._volume_multiplier("0700.HK") == 1.0
    assert em_market._volume_multiplier("NVDA") == 1.0

    frame = em_market._frame_from_klines(["2026-01-02,10,11,12,9,1000"], 100.0)
    assert frame.iloc[0]["Volume"] == 100_000


@pytest.mark.unit
def test_malformed_rows_are_skipped_not_guessed():
    frame = em_market._frame_from_klines(["not-a-row", "2026-01-02,x,11,12,9,1", ""])
    assert frame.empty


# --- price window -----------------------------------------------------------

@pytest.mark.unit
def test_a_requested_window_is_formatted_and_cut_at_the_end_date(monkeypatch):
    monkeypatch.setattr(em_market, "secid_for", lambda ticker: "1.600519")
    monkeypatch.setattr(em_market, "_fetch_klines", lambda secid, begin, end: [
        "2026-01-02,10,11,12,9,1000",
        "2026-01-03,11,12,13,10,1200",
        "2026-01-04,12,13,14,11,1400",   # after the requested end: must not appear
    ])

    text = em_market.get_stock_data("600519.SS", "2026-01-02", "2026-01-03")

    assert "# Stock data for 600519.SS from 2026-01-02 to 2026-01-03" in text
    assert "前复权" in text
    assert "2026-01-03" in text
    assert "2026-01-04" not in text
    assert "Date,Open,High,Low,Close,Volume" in text
    assert "100000" in text     # 1000 lots -> shares, as an integer


@pytest.mark.unit
def test_an_empty_window_is_no_data(monkeypatch):
    monkeypatch.setattr(em_market, "secid_for", lambda ticker: "1.600519")
    monkeypatch.setattr(em_market, "_fetch_klines", lambda *args: [])
    with pytest.raises(NoMarketDataError):
        em_market.get_stock_data("600519.SS", "2026-01-02", "2026-01-03")


@pytest.mark.unit
def test_a_stale_answer_is_refused(monkeypatch):
    monkeypatch.setattr(em_market, "secid_for", lambda ticker: "1.600519")
    monkeypatch.setattr(em_market, "_fetch_klines", lambda *args: [
        "2020-01-02,10,11,12,9,1000",
    ])
    with pytest.raises(NoMarketDataError, match="stale"):
        em_market.get_stock_data("600519.SS", "2026-01-02", "2026-01-03")


@pytest.mark.unit
def test_a_bad_rc_is_the_vendor_failing(monkeypatch):
    monkeypatch.setattr(
        em_market, "get_json_any", lambda *a, **k: {"rc": 102, "msg": "bad secid"}
    )
    with pytest.raises(VendorUnavailableError):
        em_market._fetch_klines("1.600519", "20260101", "20260102")


@pytest.mark.unit
def test_the_kline_hosts_list_a_reachable_mirror():
    # The bare push2his node resets the kline path on some mainland networks;
    # its numbered mirror must stay in the list so the vendor survives that.
    assert em_market._KLINE_URLS[0].startswith("https://push2his.eastmoney.com/")
    assert em_market._KLINE_URLS[1].startswith("https://92.push2his.eastmoney.com/")
    # The secid probe shares the list, since the quote and list nodes reset.
    assert em_secids.KLINE_URLS is em_market._KLINE_URLS


@pytest.mark.unit
def test_a_us_listing_probe_reads_the_kline_endpoint(monkeypatch):
    seen = {}

    def _get_json_any(urls, params=None, timeout=10.0, referer="x"):
        seen["urls"] = urls
        seen["params"] = params
        return {"rc": 0, "data": {"code": "AAPL", "klines": ["2026-12-04,1,2,3"]}}

    monkeypatch.setattr(em_secids, "get_json_any", _get_json_any)

    assert em_secids._listed("105.AAPL") is True
    assert seen["params"]["secid"] == "105.AAPL"
    assert set(seen["params"]) >= {"klt", "fqt", "beg", "end"}


@pytest.mark.unit
def test_an_unlisted_us_symbol_is_not_a_secid(monkeypatch):
    # A market that lacks the code answers rc 100 with no data, not a transport
    # failure — the next market number is tried instead.
    monkeypatch.setattr(
        em_secids, "get_json_any", lambda *a, **k: {"rc": 100, "data": None}
    )

    assert em_secids._listed("107.ZZZZZZ") is False


@pytest.mark.unit
def test_a_broken_kline_answer_is_not_read_as_an_absence(monkeypatch):
    monkeypatch.setattr(
        em_secids, "get_json_any", lambda *a, **k: {"rc": 1, "msg": "busy", "data": None}
    )

    with pytest.raises(VendorUnavailableError, match="rc=1"):
        em_secids._listed("105.AAPL")


# --- frame, cache and indicators -------------------------------------------

@pytest.mark.unit
def test_the_frame_is_cached_and_the_second_call_reads_the_cache(tmp_path, monkeypatch):
    calls = []

    def _rows(secid, begin, end):
        calls.append(1)
        return ["2026-01-02,10,11,12,9,1000", "2026-01-05,11,12,13,10,2000"]

    monkeypatch.setattr(em_market, "get_config", _cache(tmp_path))
    monkeypatch.setattr(em_market, "secid_for", lambda ticker: "1.600519")
    monkeypatch.setattr(em_market, "_fetch_klines", _rows)

    first = em_market.load_ohlcv_frame("600519.SS", "2026-01-05")
    second = em_market.load_ohlcv_frame("600519.SS", "2026-01-05")

    assert calls == [1]
    assert list(second.columns) == list(first.columns)
    assert (tmp_path / "600519.SS-EM-data.csv").is_file()


@pytest.mark.unit
def test_rows_after_the_analysis_date_never_reach_the_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(em_market, "get_config", _cache(tmp_path))
    monkeypatch.setattr(em_market, "secid_for", lambda ticker: "1.600519")
    monkeypatch.setattr(em_market, "_fetch_klines", lambda *args: [
        "2026-01-02,10,11,12,9,1000",
        "2026-01-05,11,12,13,10,2000",
        "2026-01-06,12,13,14,11,2500",
    ])

    frame = em_market.load_ohlcv_frame("600519.SS", "2026-01-05")

    assert pd.to_datetime(frame["Date"]).max() == pd.Timestamp("2026-01-05")


@pytest.mark.unit
def test_an_indicator_report_names_its_values_and_description(tmp_path, monkeypatch):
    frame = pd.DataFrame({
        "Date": pd.bdate_range("2026-01-02", periods=40),
        "Open": [10 + i * 0.1 for i in range(40)],
        "High": [11 + i * 0.1 for i in range(40)],
        "Low": [9 + i * 0.1 for i in range(40)],
        "Close": [10.5 + i * 0.1 for i in range(40)],
        "Volume": [1000 + i for i in range(40)],
    })
    monkeypatch.setattr(em_market, "load_ohlcv_frame", lambda *a, **k: frame)

    text = em_market.get_indicators("600519.SS", "rsi", "2026-02-25", 10)

    assert "## rsi values from 2026-02-15 to 2026-02-25:" in text
    assert "RSI: Measures momentum" in text


# --- the HTTP edge ----------------------------------------------------------

@pytest.mark.unit
def test_a_transient_reset_is_retried_once(monkeypatch):
    monkeypatch.setattr(em_common.time, "sleep", lambda seconds: None)
    answers = [requests.ConnectionError("reset"), "ok"]

    class _Response:
        status_code = 200
        text = "ok"

        def raise_for_status(self):
            pass

    def _get(*args, **kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response()

    monkeypatch.setattr(em_common._SESSION, "get", _get)
    assert em_common.get_text("https://example.invalid") == "ok"


@pytest.mark.unit
def test_a_persistent_failure_is_vendor_unavailable(monkeypatch):
    monkeypatch.setattr(em_common.time, "sleep", lambda seconds: None)

    def _get(*args, **kwargs):
        raise requests.ConnectionError("reset")

    monkeypatch.setattr(em_common._SESSION, "get", _get)
    with pytest.raises(VendorUnavailableError):
        em_common.get_text("https://example.invalid")


@pytest.mark.unit
def test_a_throttled_host_is_skipped_instead_of_retried_every_call(monkeypatch):
    monkeypatch.setattr(em_common.time, "sleep", lambda seconds: None)
    calls = []

    def _get(*args, **kwargs):
        calls.append(1)
        raise requests.ConnectionError("reset")

    monkeypatch.setattr(em_common._SESSION, "get", _get)
    with pytest.raises(VendorUnavailableError):
        em_common.get_text("https://push2his.example/kline")
    attempts = len(calls)

    with pytest.raises(VendorUnavailableError, match="cooling down"):
        em_common.get_text("https://push2his.example/kline")

    assert len(calls) == attempts   # the cooled-down host was not tried again


@pytest.mark.unit
def test_get_json_any_falls_through_to_the_next_host(monkeypatch):
    calls = []

    def _get_json(url, params=None, timeout=10.0, referer="x"):
        calls.append(url)
        if url == "https://push2his.example/kline":
            raise VendorUnavailableError("reset")
        return {"rc": 0, "data": {"klines": ["2026-01-02,1,2,3,0.5,100"]}}

    monkeypatch.setattr(em_common, "get_json", _get_json)
    payload = em_common.get_json_any(
        ("https://push2his.example/kline", "https://92.push2his.example/kline")
    )

    assert payload["rc"] == 0
    assert calls == [
        "https://push2his.example/kline",
        "https://92.push2his.example/kline",
    ]


@pytest.mark.unit
def test_get_json_any_reports_the_last_failure(monkeypatch):
    def _get_json(*args, **kwargs):
        raise VendorUnavailableError("reset")

    monkeypatch.setattr(em_common, "get_json", _get_json)
    with pytest.raises(VendorUnavailableError, match="reset"):
        em_common.get_json_any(("https://a.example", "https://b.example"))
