"""Starting the desktop app: where it finds the checkout, its .env and its files."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from desktop.__main__ import _prepare_environment
from desktop.paths import env_file, find_project_root


@pytest.mark.unit
def test_the_project_root_can_be_given(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("TRADINGAGENTS_PROJECT_ROOT", str(tmp_path))
    assert find_project_root() == tmp_path.resolve()


@pytest.mark.unit
def test_the_checkout_is_found_from_its_own_location(monkeypatch):
    monkeypatch.delenv("TRADINGAGENTS_PROJECT_ROOT", raising=False)
    root = Path(__file__).resolve().parents[1]
    # Searching from this test file's directory walks up to the checkout.
    assert find_project_root(Path(__file__)) == root


@pytest.mark.unit
def test_the_env_file_is_the_checkout_root(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("TRADINGAGENTS_ENV_FILE", raising=False)
    assert env_file(tmp_path) == tmp_path / ".env"
    monkeypatch.setenv("TRADINGAGENTS_ENV_FILE", str(tmp_path / "custom.env"))
    assert env_file(tmp_path) == tmp_path / "custom.env"


@pytest.mark.unit
def test_the_checkout_env_is_loaded_into_the_environment(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRADINGAGENTS_OUTPUT_LANGUAGE", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_PROJECT_ROOT", str(tmp_path))
    (tmp_path / ".env").write_text(
        "TRADINGAGENTS_OUTPUT_LANGUAGE=Chinese\n", encoding="utf-8"
    )

    _prepare_environment(tmp_path)

    assert os.environ["TRADINGAGENTS_OUTPUT_LANGUAGE"] == "Chinese"
    assert os.environ["TRADINGAGENTS_PROJECT_ROOT"] == str(tmp_path)


@pytest.mark.unit
def test_an_already_exported_setting_wins_over_the_file(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TRADINGAGENTS_OUTPUT_LANGUAGE", "Japanese")
    monkeypatch.setenv("TRADINGAGENTS_PROJECT_ROOT", str(tmp_path))
    (tmp_path / ".env").write_text(
        "TRADINGAGENTS_OUTPUT_LANGUAGE=Chinese\n", encoding="utf-8"
    )

    _prepare_environment(tmp_path)

    assert os.environ["TRADINGAGENTS_OUTPUT_LANGUAGE"] == "Japanese"
