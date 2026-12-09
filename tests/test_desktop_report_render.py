"""The pages the window shows: the project report, state logs, markdown previews."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from desktop.report_render import (
    load_report_html,
    markdown_page,
    rating_tone,
    section_to_html,
    state_to_html,
)

STATE = {
    "company_of_interest": "NVDA",
    "trade_date": "2026-01-05",
    "market_report": "## 趋势\n上涨",
    "sentiment_report": "情绪偏多",
    "news_report": "新闻",
    "fundamentals_report": "基本面",
    "investment_debate_state": {
        "bull_history": "看多", "bear_history": "看空", "history": "", "current_response": "",
    },
    "risk_debate_state": {
        "aggressive_history": "激进", "conservative_history": "保守",
        "neutral_history": "中性", "history": "",
    },
    "investment_plan": "研究结论",
    "trader_investment_plan": "交易计划",
    "final_trade_decision": "- **Rating**: Buy\n\n买入并持有",
}

SETTINGS = {
    "version": "0.0.0",
    "llm_provider": "openai",
    "deep_think_llm": "d",
    "quick_think_llm": "q",
    "analysts": ["market"],
    "max_debate_rounds": 1,
    "max_risk_discuss_rounds": 1,
}


@pytest.mark.unit
def test_the_finished_state_renders_the_project_report():
    html = state_to_html(STATE, SETTINGS)
    assert "NVDA" in html
    assert "Buy" in html
    assert "买入并持有" in html
    assert "--paper: #fbfbfa" in html   # pinned to the app's light palette


@pytest.mark.unit
def test_a_state_log_renders_from_json(tmp_path: Path):
    log = tmp_path / "state.json"
    log.write_text(json.dumps({**STATE, "run_settings": SETTINGS}), encoding="utf-8")
    html = load_report_html(log)
    assert "NVDA" in html


@pytest.mark.unit
def test_a_saved_html_page_is_pinned_to_the_light_palette(tmp_path: Path):
    page = tmp_path / "report.html"
    page.write_text("<html><head></head><body><h1>NVDA</h1></body></html>", encoding="utf-8")
    html = load_report_html(page)
    assert "NVDA" in html
    assert "--paper: #fbfbfa" in html


@pytest.mark.unit
def test_a_markdown_file_becomes_a_page(tmp_path: Path):
    path = tmp_path / "complete_report.md"
    path.write_text("# Trading Analysis Report: NVDA", encoding="utf-8")
    html = load_report_html(path)
    assert "Trading Analysis Report" in html


@pytest.mark.unit
def test_markdown_previews_do_not_render_raw_html():
    html = section_to_html("market_report", "<script>alert(1)</script>")
    assert "<script>" not in html
    assert "技术面分析" in html


@pytest.mark.unit
def test_an_unknown_file_type_is_refused(tmp_path: Path):
    with pytest.raises(ValueError):
        load_report_html(tmp_path / "notes.csv")


@pytest.mark.unit
def test_an_empty_report_directory_is_refused(tmp_path: Path):
    with pytest.raises(ValueError):
        load_report_html(tmp_path)


@pytest.mark.unit
def test_markdown_pages_carry_their_title():
    page = markdown_page("# 标题", "记忆日志")
    assert "记忆日志" in page
    assert "#fbfbfa" in page


@pytest.mark.unit
@pytest.mark.parametrize("rating, tone", [
    ("Buy", "good"),
    ("Overweight", "good"),
    ("Hold", "neutral"),
    ("Underweight", "bad"),
    ("Sell", "bad"),
    ("REVIEW", "review"),
])
def test_a_rating_reads_in_its_direction(rating, tone):
    assert rating_tone(rating) == tone
