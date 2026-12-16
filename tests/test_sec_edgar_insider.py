"""SEC Form 4 insider filings: trades as they were disclosed, newest first."""

from __future__ import annotations

import pytest

from tradingagents.dataflows.errors import NoMarketDataError, VendorUnavailableError
from tradingagents.dataflows.vendors import sec_edgar

TICKER_MAP = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}

SUBMISSIONS = {"filings": {"recent": {
    "form": ["4", "4/A", "10-K", "4"],
    "filingDate": ["2026-12-03", "2026-12-05", "2026-11-01", "2026-06-01"],
    "accessionNumber": [
        "0001140361-26-046868",
        "0001140361-26-046999",
        "0000320193-26-000001",
        "0001140361-26-020000",
    ],
    "primaryDocument": [
        "xslF345X06/form4.xml",
        "xslF345X06/form4.xml",
        "aapl-10k.htm",
        "form4.xml",
    ],
}}}

FORM4 = """<?xml version="1.0"?>
<ownershipDocument>
  <documentType>4</documentType>
  <periodOfReport>2026-12-01</periodOfReport>
  <issuer>
    <issuerCik>0000320193</issuerCik>
    <issuerName>Apple Inc.</issuerName>
    <issuerTradingSymbol>AAPL</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Newstead Jennifer</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>false</isDirector>
      <isOfficer>true</isOfficer>
      <officerTitle>SVP, GC and Government Affairs</officerTitle>
      <isTenPercentOwner>false</isTenPercentOwner>
      <isOther>false</isOther>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-12-01</value></transactionDate>
      <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>2398</value></transactionShares>
        <transactionPricePerShare><value>350.93</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>20404</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
      <ownershipNature>
        <directOrIndirectOwnership><value>D</value></directOrIndirectOwnership>
      </ownershipNature>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""


@pytest.fixture(autouse=True)
def _no_network(tmp_path, monkeypatch):
    monkeypatch.setattr(sec_edgar, "get_config", lambda: {"data_cache_dir": str(tmp_path)})
    monkeypatch.setattr(
        sec_edgar,
        "_fetch_json",
        lambda url: TICKER_MAP if "company_tickers" in url else SUBMISSIONS,
    )


@pytest.mark.unit
def test_form4_sale_is_rendered_with_amount_and_ownership(monkeypatch):
    monkeypatch.setattr(sec_edgar, "_fetch_text", lambda url: FORM4)

    out = sec_edgar.get_insider_transactions("AAPL", "2026-12-04")

    assert "Newstead Jennifer" in out
    assert "SVP, GC and Government Affairs" in out
    assert "| 2026-12-03 | 4 | 2026-12-01 |" in out
    assert "| S |" in out
    assert "2,398" in out and "350.93" in out and "841,530.14" in out
    assert "20,404" in out
    assert "filed on or before 2026-12-04" in out


@pytest.mark.unit
def test_the_rendered_xsl_document_is_not_fetched_instead_of_the_raw_xml(monkeypatch):
    requested = []

    def _fetch(url):
        requested.append(url)
        return FORM4

    monkeypatch.setattr(sec_edgar, "_fetch_text", _fetch)
    sec_edgar.get_insider_transactions("AAPL", "2026-12-04")

    assert requested
    assert all("xslF345X06" not in url for url in requested)
    assert all(url.endswith("/form4.xml") for url in requested)


@pytest.mark.unit
def test_filings_after_the_analysis_date_are_not_read(monkeypatch):
    requested = []

    def _fetch(url):
        requested.append(url)
        return FORM4

    monkeypatch.setattr(sec_edgar, "_fetch_text", _fetch)
    sec_edgar.get_insider_transactions("AAPL", "2026-12-04")

    # The 4/A filed on 2026-12-05 is later than the run; the June Form 4 is not.
    assert any("046868" in url for url in requested)
    assert any("020000" in url for url in requested)
    assert not any("046999" in url for url in requested)


@pytest.mark.unit
def test_a_non_us_filer_is_reported_as_such():
    with pytest.raises(NoMarketDataError, match="not a US SEC filer"):
        sec_edgar.get_insider_transactions("0700.HK", "2026-12-04")


@pytest.mark.unit
def test_a_us_filer_without_form4_filings_says_so(monkeypatch):
    monkeypatch.setattr(
        sec_edgar,
        "_fetch_json",
        lambda url: TICKER_MAP if "company_tickers" in url else {"filings": {"recent": {}}},
    )
    out = sec_edgar.get_insider_transactions("AAPL", "2026-12-04")
    assert "No Form 4 insider filings" in out


@pytest.mark.unit
def test_unreadable_documents_fall_through_to_the_next_vendor(monkeypatch):
    def _broken(url):
        raise VendorUnavailableError("SEC EDGAR request failed (503)")

    monkeypatch.setattr(sec_edgar, "_fetch_text", _broken)
    with pytest.raises(VendorUnavailableError):
        sec_edgar.get_insider_transactions("AAPL", "2026-12-04")
