"""Eastmoney's proxy is opt-in and scoped to that one vendor."""

from __future__ import annotations

import pytest

import tradingagents.dataflows.vendors.eastmoney.common as em


class _Response:
    status_code = 200
    text = '{"rc":0,"data":{}}'

    def raise_for_status(self):
        return None


@pytest.mark.unit
def test_eastmoney_is_direct_by_default(monkeypatch):
    monkeypatch.delenv(em.EASTMONEY_PROXY_ENV, raising=False)
    monkeypatch.delenv("TRADINGAGENTS_CN_PROXY", raising=False)

    assert em._proxies() == {"http": None, "https": None}


@pytest.mark.unit
def test_the_env_routes_eastmoney_through_the_proxy(monkeypatch):
    monkeypatch.setenv(em.EASTMONEY_PROXY_ENV, "http://127.0.0.1:7890")

    assert em._proxies() == {
        "http": "http://127.0.0.1:7890",
        "https": "http://127.0.0.1:7890",
    }


@pytest.mark.unit
@pytest.mark.parametrize("value", ["direct", "DIRECT", " none ", "off"])
def test_a_direct_keyword_keeps_the_direct_connection(monkeypatch, value):
    monkeypatch.setenv(em.EASTMONEY_PROXY_ENV, value)

    assert em._proxies() == {"http": None, "https": None}


@pytest.mark.unit
def test_get_text_hands_the_configured_proxy_to_requests(monkeypatch):
    captured: dict = {}

    def _get(url, **kwargs):
        captured.update(kwargs)
        return _Response()

    monkeypatch.setenv(em.EASTMONEY_PROXY_ENV, "http://127.0.0.1:7890")
    monkeypatch.setattr(em._SESSION, "get", _get)
    em.reset_cooldowns()

    assert em.get_text("https://push2his.eastmoney.com/api/qt/stock/kline/get") == _Response.text
    assert captured["proxies"]["https"] == "http://127.0.0.1:7890"
