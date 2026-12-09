"""Chinese exchange/code mapping shared by the domestic vendors."""

import pytest

from tradingagents.dataflows.cn_market import cn_listing, eastmoney_secid, sina_symbol


@pytest.mark.unit
@pytest.mark.parametrize("ticker, expected", [
    ("600519.SS", ("sh", "600519")),
    ("600519.SH", ("sh", "600519")),   # users spell Shanghai both ways
    ("000001.SZ", ("sz", "000001")),
    ("300750.SZ", ("sz", "300750")),
    ("0700.HK", ("hk", "00700")),
    ("700.HK", ("hk", "00700")),
    ("600519", ("sh", "600519")),      # bare A-share code, by prefix
    ("000001", ("sz", "000001")),
    ("NVDA", None),
    ("^GSPC", None),
    ("GC=F", None),
    ("830799.BJ", None),               # Beijing exchange is not served
])
def test_a_symbol_is_read_as_its_listing(ticker, expected):
    assert cn_listing(ticker) == expected


@pytest.mark.unit
def test_the_codes_each_vendor_needs():
    assert eastmoney_secid("600519.SS") == "1.600519"
    assert eastmoney_secid("000001.SZ") == "0.000001"
    assert eastmoney_secid("0700.HK") == "116.00700"
    assert eastmoney_secid("NVDA") is None

    assert sina_symbol("600519.SS") == "sh600519"
    assert sina_symbol("0700.HK") == "hk00700"
    assert sina_symbol("NVDA") is None
