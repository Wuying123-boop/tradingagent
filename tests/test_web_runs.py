"""Run events: the Chinese rewrite of the final decision and the trace snapshot."""

from __future__ import annotations

from web.runs import Run, localize_decision


def test_labels_and_rating_become_chinese():
    text = (
        "**Rating**: Buy\n\n"
        "**Executive Summary**: The caller should wait.\n\n"
        "FINAL TRANSACTION PROPOSAL: **HOLD**"
    )
    out = localize_decision(text, "Chinese")
    assert "**评级**：买入" in out
    assert "**执行摘要**：" in out
    assert "最终交易建议：" in out
    assert "持有" in out
    assert "Rating" not in out


def test_tool_identifiers_become_chinese():
    out = localize_decision(
        "close_50_sma crossed above close_200_sma while macd and boll_ub rose",
        "Chinese",
    )
    assert "50日均线" in out
    assert "200日均线" in out
    assert "布林上轨" in out
    assert "close_" not in out


def test_english_runs_pass_through():
    text = "**Rating**: Buy"
    assert localize_decision(text, "English") == text


def test_other_languages_get_the_same_rewrite():
    assert "评级" in localize_decision("**Rating**: Sell", "日本語")


class _Settings:
    ticker = "NVDA"
    trade_date = "2026-12-05"
    output_language = "Chinese"

    def analyst_keys(self):
        return ["market"]


def test_final_section_html_is_localized_in_the_event_feed():
    run = Run("0123456789ab", _Settings())
    run.emit(
        "section",
        {"section": "final_trade_decision", "content": "**Rating**: Overweight"},
    )
    event = run.events()[0]
    assert "评级" in event["data"]["html"]
    assert "增持" in event["data"]["html"]
    # The stored markdown keeps the English label the program parses.
    assert run.final_decision == "**Rating**: Overweight"


def test_events_snapshot_is_a_copy():
    run = Run("0123456789ab", _Settings())
    run.emit("phase", "开始")
    snapshot = run.events()
    snapshot.clear()
    assert len(run.events()) == 1


def test_agent_messages_are_kept_whole():
    run = Run("0123456789ab", _Settings())
    body = "技术面复盘：" + "数据" * 5000
    run.emit("message", {"type": "Agent", "content": body})
    event = run.events()[0]
    assert event["data"]["text"] == body
    assert "已截断" not in event["data"]["text"]
