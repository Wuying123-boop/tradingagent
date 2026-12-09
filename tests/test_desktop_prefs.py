"""What the window remembers between launches."""

from __future__ import annotations

from pathlib import Path

import pytest

from desktop import prefs


@pytest.mark.unit
def test_defaults_are_loaded_when_nothing_is_saved(tmp_path: Path):
    data = prefs.load(tmp_path / "missing.json")
    assert data["form"]["output_language"] == "Chinese"
    assert data["form"]["analysts"] == ["market", "social", "news", "fundamentals"]
    assert data["config"]["results_dir"] == ""


@pytest.mark.unit
def test_a_partial_file_keeps_the_other_defaults(tmp_path: Path):
    path = tmp_path / "prefs.json"
    path.write_text('{"form": {"ticker": "NVDA"}}', encoding="utf-8")
    data = prefs.load(path)
    assert data["form"]["ticker"] == "NVDA"
    assert data["form"]["research_depth"] == 1
    assert data["window"]["width"] == 1400


@pytest.mark.unit
def test_a_corrupt_file_reads_as_defaults(tmp_path: Path):
    path = tmp_path / "prefs.json"
    path.write_text("{not json", encoding="utf-8")
    assert prefs.load(path)["form"]["ticker"] == ""


@pytest.mark.unit
def test_loading_does_not_mutate_the_built_in_defaults(tmp_path: Path):
    data = prefs.load(tmp_path / "missing.json")
    data["form"]["ticker"] = "CHANGED"
    assert prefs.DEFAULTS["form"]["ticker"] == ""


@pytest.mark.unit
def test_saving_round_trips(tmp_path: Path):
    path = tmp_path / "prefs.json"
    data = prefs.load(path)
    data["form"]["ticker"] = "AAPL"
    data["config"]["temperature"] = "0.2"

    prefs.save(data, path)

    reloaded = prefs.load(path)
    assert reloaded["form"]["ticker"] == "AAPL"
    assert reloaded["config"]["temperature"] == "0.2"


@pytest.mark.unit
def test_a_write_that_cannot_land_is_swallowed(tmp_path: Path):
    data = prefs.load(tmp_path / "missing.json")
    data["form"]["ticker"] = "NEW"
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where a directory would be", encoding="utf-8")

    prefs.save(data, blocker / "prefs.json")   # must not raise

    assert data["form"]["ticker"] == "NEW"
