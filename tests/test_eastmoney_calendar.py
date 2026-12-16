"""Eastmoney A-share earnings appointment calendar."""

from __future__ import annotations

import pytest

from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
)
from tradingagents.dataflows.vendors.eastmoney import calendar as em_calendar

ROWS = [
    {
        "SECURITY_CODE": "600519",
        "REPORT_DATE": "2026-09-30 00:00:00",
        "FIRST_APPOINT_DATE": "2026-10-31 00:00:00",
        "FIRST_CHANGE_DATE": None,
        "SECOND_CHANGE_DATE": None,
        "THIRD_CHANGE_DATE": None,
        "ACTUAL_PUBLISH_DATE": "2026-10-31 00:00:00",
    },
    {
        "SECURITY_CODE": "600519",
        "REPORT_DATE": "2026-12-31 00:00:00",
        "FIRST_APPOINT_DATE": "2027-01-15 00:00:00",
        "FIRST_CHANGE_DATE": "2027-01-22 00:00:00",
        "SECOND_CHANGE_DATE": None,
        "THIRD_CHANGE_DATE": None,
        "ACTUAL_PUBLISH_DATE": None,
    },
    {
        "SECURITY_CODE": "600519",
        "REPORT_DATE": "2026-06-30 00:00:00",
        "FIRST_APPOINT_DATE": "2026-08-15 00:00:00",
        "FIRST_CHANGE_DATE": None,
        "SECOND_CHANGE_DATE": None,
        "THIRD_CHANGE_DATE": None,
        "ACTUAL_PUBLISH_DATE": "2026-08-15 00:00:00",
    },
]


def _payload(rows):
    return {"success": True, "result": {"data": rows}}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(em_calendar, "get_json", lambda *args, **kwargs: _payload(ROWS))


@pytest.mark.unit
def test_a_live_run_lists_reported_and_scheduled_events():
    out = em_calendar.get_earnings_calendar("600519.SS", "2026-12-10", 60, 60)

    assert "2026-10-31" in out and "reported" in out
    # The revised appointment supersedes the first one for a live run.
    assert "2027-01-22" in out and "scheduled" in out
    assert "2027-01-15" not in out
    assert "2026 Q3" in out and "2026 annual" in out


@pytest.mark.unit
def test_a_historical_run_only_uses_actual_disclosures_by_that_date():
    out = em_calendar.get_earnings_calendar("600519.SS", "2026-11-05", 60, 60)

    assert "2026-10-31" in out and "reported" in out
    assert "2027-01-22" not in out
    assert "2026-08-15" not in out  # outside the 60-day lookback
    assert "Point-in-time" in out and "not point-in-time" in out


@pytest.mark.unit
def test_a_non_a_share_ticker_defers_to_the_next_vendor():
    with pytest.raises(VendorNotConfiguredError):
        em_calendar.get_earnings_calendar("AAPL", "2026-12-10")


@pytest.mark.unit
def test_a_company_without_appointment_rows_is_reported_as_missing(monkeypatch):
    monkeypatch.setattr(em_calendar, "get_json", lambda *args, **kwargs: _payload([]))
    with pytest.raises(NoMarketDataError, match="no earnings appointment rows"):
        em_calendar.get_earnings_calendar("600519.SS", "2026-12-10")
