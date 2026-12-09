"""Reading previous runs back from the results directory."""

from __future__ import annotations

from pathlib import Path

import pytest

from desktop.history import memory_log_text, scan


def _report(root: Path, ticker: str = "NVDA", date: str = "2026-01-01",
            rating: str = "Buy") -> Path:
    folder = root / "reports" / f"{ticker}_20260101_120000"
    folder.mkdir(parents=True)
    (folder / "complete_report.md").write_text(
        f"# Trading Analysis Report: {ticker}\n\n"
        f"- Analysis date: {date}\n"
        f"- Rating: {rating}\n\n## I. Analyst Team Reports\n",
        encoding="utf-8",
    )
    return folder


@pytest.mark.unit
def test_reports_and_state_logs_are_both_listed(tmp_path: Path):
    _report(tmp_path)
    logs = tmp_path / "NVDA" / "TradingAgentsStrategy_logs"
    logs.mkdir(parents=True)
    (logs / "full_states_log_2026-01-02.json").write_text(
        '{"company_of_interest": "NVDA", "final_rating": "Sell"}', encoding="utf-8"
    )

    entries = scan(tmp_path)

    assert {entry.kind for entry in entries} == {"报告", "记录"}
    report = next(entry for entry in entries if entry.kind == "报告")
    assert (report.ticker, report.trade_date, report.rating) == ("NVDA", "2026-01-01", "Buy")
    log = next(entry for entry in entries if entry.kind == "记录")
    assert (log.ticker, log.trade_date, log.rating) == ("NVDA", "2026-01-02", "Sell")


@pytest.mark.unit
def test_an_empty_directory_lists_nothing(tmp_path: Path):
    assert scan(tmp_path) == []


@pytest.mark.unit
def test_a_report_without_a_markdown_header_falls_back_to_the_folder_name(tmp_path: Path):
    folder = tmp_path / "reports" / "0700.HK_20260101_120000"
    folder.mkdir(parents=True)
    (folder / "complete_report.html").write_text("<html></html>", encoding="utf-8")

    entries = scan(tmp_path)

    assert len(entries) == 1
    assert entries[0].ticker == "0700.HK"


@pytest.mark.unit
def test_a_broken_state_log_does_not_break_the_list(tmp_path: Path):
    logs = tmp_path / "NVDA" / "TradingAgentsStrategy_logs"
    logs.mkdir(parents=True)
    (logs / "full_states_log_2026-01-02.json").write_text("{broken", encoding="utf-8")

    entries = scan(tmp_path)

    assert len(entries) == 1
    assert entries[0].rating == ""


@pytest.mark.unit
def test_the_memory_log_reads_or_is_empty(tmp_path: Path):
    assert memory_log_text(tmp_path / "missing.md") == ""
    path = tmp_path / "memory.md"
    path.write_text("# Memory\n", encoding="utf-8")
    assert memory_log_text(path) == "# Memory\n"
