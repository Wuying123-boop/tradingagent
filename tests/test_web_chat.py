"""Tests for reading ticker and date out of a free-text chat message."""

from __future__ import annotations

import pytest

from web.chat import find_date, find_ticker


@pytest.mark.parametrize(
    "message,expected",
    [
        ("分析 NVDA", "NVDA"),
        ("帮我看看 AAPL 2026-11-28", "AAPL"),
        ("分析 0700.HK", "0700.HK"),
        ("分析 600519", "600519"),
        ("看看 BTC-USD", "BTC-USD"),
        ("分析 gc=f", "GC=F"),
        ("分析 nvda", "NVDA"),
    ],
)
def test_find_ticker_recognises_symbols(message, expected):
    assert find_ticker(message) == expected


@pytest.mark.parametrize(
    "message",
    [
        "你好",
        "hello there",
        "市场怎么样？",
        "分析一下 2026-12-07 的行情",
        "",
    ],
)
def test_find_ticker_ignores_plain_chat(message):
    assert find_ticker(message) is None


def test_find_ticker_prefers_suffixed_symbol_over_words():
    # Earlier bare words must not outrank the exchange-suffixed symbol.
    assert find_ticker("please check 0700.HK for me") == "0700.HK"


@pytest.mark.parametrize(
    "message,expected",
    [
        ("分析 0700.HK 2026-11-28", "2026-11-28"),
        ("2026-01-05", "2026-01-05"),
        ("分析 NVDA", None),
        ("", None),
    ],
)
def test_find_date_extracts_iso_dates(message, expected):
    assert find_date(message) == expected
