"""The Guba sentiment source: the A-share replacement for Reddit."""

from __future__ import annotations

import json

import pytest

import tradingagents.dataflows.vendors.guba as guba


def _html(posts: list[dict]) -> str:
    return "<html><script>var article_list=" + json.dumps({"re": posts}, ensure_ascii=False) + ";</script></html>"


def _post(title: str, published: str, clicks: int = 10, comments: int = 2) -> dict:
    return {
        "post_title": title,
        "post_publish_time": published,
        "post_click_count": clicks,
        "post_comment_count": comments,
    }


class _Response:
    def __init__(self, text: str):
        self.content = text.encode("utf-8")

    def raise_for_status(self):
        return None


@pytest.mark.unit
def test_only_a_share_tickers_have_a_guba_board():
    assert guba.guba_code("600519") == "600519"
    assert guba.guba_code("000001.SZ") == "000001"
    assert guba.guba_code("0700.HK") is None
    assert guba.guba_code("AAPL") is None


@pytest.mark.unit
def test_posts_are_clipped_to_the_analysis_window(monkeypatch):
    html = _html([
        _post("茅台今天放量", "2026-12-08 10:00:00"),
        _post("一个月前的旧帖", "2026-11-01 09:00:00"),
    ])
    monkeypatch.setattr(guba.requests, "get", lambda *a, **k: _Response(html))

    block = guba.fetch_guba_posts("600519", start_date="2026-12-02", end_date="2026-12-08")

    assert "茅台今天放量" in block
    assert "一个月前的旧帖" not in block
    assert "阅读 10" in block


@pytest.mark.unit
def test_non_a_share_tickers_report_that_guba_does_not_apply(monkeypatch):
    monkeypatch.setattr(guba.requests, "get", lambda *a, **k: _Response(_html([])))

    block = guba.fetch_guba_posts("AAPL")

    assert "not applicable" in block


@pytest.mark.unit
def test_a_failed_fetch_is_never_reported_as_an_absence_of_discussion(monkeypatch):
    def _boom(*args, **kwargs):
        import requests

        raise requests.ConnectionError("reset")

    monkeypatch.setattr(guba.requests, "get", _boom)

    block = guba.fetch_guba_posts("600519")

    assert "unavailable" in block
    assert "not an absence of discussion" in block
