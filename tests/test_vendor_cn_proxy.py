"""The shared CN proxy: one switch for Eastmoney and Tencent, per-vendor overrides."""

from __future__ import annotations

import pytest

import tradingagents.dataflows.net as net
import tradingagents.dataflows.vendors.eastmoney.common as em
import tradingagents.dataflows.vendors.tencent.common as tc


@pytest.mark.unit
def test_the_shared_cn_proxy_applies_to_both_vendors(monkeypatch):
    monkeypatch.delenv(em.EASTMONEY_PROXY_ENV, raising=False)
    monkeypatch.delenv(tc.TENCENT_PROXY_ENV, raising=False)
    monkeypatch.setenv(net.CN_PROXY_ENV, "http://127.0.0.1:7890")

    expected = {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}
    assert em._proxies() == expected
    assert tc._proxies() == expected


@pytest.mark.unit
def test_a_vendor_override_beats_the_shared_proxy(monkeypatch):
    monkeypatch.setenv(net.CN_PROXY_ENV, "http://127.0.0.1:7890")
    monkeypatch.setenv(tc.TENCENT_PROXY_ENV, "http://127.0.0.1:10809")

    assert tc._proxies() == {"http": "http://127.0.0.1:10809", "https": "http://127.0.0.1:10809"}
    assert em._proxies() == {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}


@pytest.mark.unit
def test_a_direct_override_wins_over_the_shared_proxy(monkeypatch):
    monkeypatch.setenv(net.CN_PROXY_ENV, "http://127.0.0.1:7890")
    monkeypatch.setenv(tc.TENCENT_PROXY_ENV, "direct")

    assert tc._proxies() == {"http": None, "https": None}


@pytest.mark.unit
def test_everything_is_direct_without_any_env(monkeypatch):
    for name in (net.CN_PROXY_ENV, em.EASTMONEY_PROXY_ENV, tc.TENCENT_PROXY_ENV):
        monkeypatch.delenv(name, raising=False)

    assert em._proxies() == {"http": None, "https": None}
    assert tc._proxies() == {"http": None, "https": None}


@pytest.mark.unit
def test_tencent_hands_the_configured_proxy_to_requests(monkeypatch):
    captured: dict = {}

    class _Response:
        status_code = 200
        text = '{"code":0}'

        def raise_for_status(self):
            return None

    def _get(url, **kwargs):
        captured.update(kwargs)
        return _Response()

    monkeypatch.setenv(tc.TENCENT_PROXY_ENV, "http://127.0.0.1:7890")
    monkeypatch.setattr(tc._SESSION, "get", _get)

    assert tc.get_text("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get") == _Response.text
    assert captured["proxies"]["https"] == "http://127.0.0.1:7890"
