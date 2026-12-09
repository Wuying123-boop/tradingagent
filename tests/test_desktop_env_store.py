"""API keys: reading their presence from .env and writing one back."""

from __future__ import annotations

from pathlib import Path

import pytest

from desktop import env_store


@pytest.mark.unit
def test_a_saved_key_goes_to_the_env_file_and_the_process(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    env_path = tmp_path / ".env"

    variable = env_store.save_key("deepseek", "sk-test-123456", env_path)

    assert variable == "DEEPSEEK_API_KEY"
    assert "sk-test-123456" in env_path.read_text(encoding="utf-8")
    state = env_store.status("deepseek", env_path)
    assert state["present"] is True
    assert state["source"] == ".env"
    assert "sk-test-123456" not in state["masked"]


@pytest.mark.unit
def test_a_file_key_reads_as_coming_from_the_file(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "from-env")
    env_path = tmp_path / ".env"
    env_path.write_text("OPENAI_API_KEY=from-file\n", encoding="utf-8")
    assert env_store.status("openai", env_path)["source"] == ".env"


@pytest.mark.unit
def test_an_environment_key_is_shown_as_such(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-only")
    state = env_store.status("openai", tmp_path / ".env")
    assert state["present"] is True
    assert state["source"] == "env"


@pytest.mark.unit
def test_clearing_removes_it_from_both(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    env_path = tmp_path / ".env"
    env_store.save_key("deepseek", "sk-abc-123456", env_path)

    env_store.clear_key("deepseek", env_path)

    assert env_store.status("deepseek", env_path)["present"] is False


@pytest.mark.unit
def test_a_key_is_never_shown_whole(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    env_path = tmp_path / ".env"
    env_store.save_key("openai", "sk-very-secret-value", env_path)
    masked = env_store.status("openai", env_path)["masked"]
    assert "very-secret" not in masked
    assert masked.startswith("sk-v")
    assert masked.endswith("alue")


@pytest.mark.unit
def test_local_and_keyless_providers_need_no_key():
    assert env_store.requires_key("openai") is True
    assert env_store.requires_key("ollama") is False
    assert env_store.requires_key("openai_compatible") is False
    assert env_store.requires_key("bedrock") is False


@pytest.mark.unit
def test_a_provider_without_a_key_variable_reports_nothing(tmp_path: Path):
    state = env_store.status("ollama", tmp_path / ".env")
    assert state["var"] is None
    assert state["present"] is False


@pytest.mark.unit
def test_an_empty_key_is_refused(tmp_path: Path):
    with pytest.raises(ValueError):
        env_store.save_key("openai", "   ", tmp_path / ".env")


@pytest.mark.unit
def test_every_keyed_provider_can_be_listed(tmp_path: Path):
    listed = env_store.statuses(tmp_path / ".env")
    providers = {item["provider"] for item in listed}
    assert "openai" in providers
    assert all(item["var"] for item in listed)
