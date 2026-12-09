"""The desktop form's values, as the run config the graph reads."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from desktop import env_store
from desktop.run_settings import RunSettings
from tradingagents import default_config


def _today() -> str:
    return datetime.date.today().isoformat()


def _settings(**overrides) -> RunSettings:
    values = {
        "ticker": "nvda",
        "trade_date": _today(),
        "analysts": ["market", "news"],
        "llm_provider": "openai",
        "quick_think_llm": "gpt-6-luna",
        "deep_think_llm": "gpt-6-sol",
        "output_language": "Chinese",
        "research_depth": 3,
    }
    values.update(overrides)
    return RunSettings(**values)


@pytest.mark.unit
def test_the_form_becomes_the_graph_config():
    config = _settings().build_config()
    assert config["llm_provider"] == "openai"
    assert config["quick_think_llm"] == "gpt-6-luna"
    assert config["deep_think_llm"] == "gpt-6-sol"
    assert config["output_language"] == "Chinese"
    assert config["max_debate_rounds"] == 3
    assert config["max_risk_discuss_rounds"] == 3
    assert config["backend_url"] == "https://api.openai.com/v1"


@pytest.mark.unit
def test_a_regional_provider_uses_its_own_endpoint():
    config = _settings(llm_provider="qwen-cn").build_config()
    assert config["backend_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"


@pytest.mark.unit
def test_the_ticker_and_asset_type_are_canonical():
    settings = _settings(ticker="btcusd")
    assert settings.canonical_ticker() == "BTC-USD"
    assert settings.asset_type() == "crypto"


@pytest.mark.unit
def test_validation_names_every_problem_at_once():
    problems = _settings(
        ticker="not a ticker!", trade_date="2999-01-01", analysts=[], quick_think_llm=""
    ).validate()
    assert len(problems) >= 4
    assert any("标的" in problem for problem in problems)
    assert any("日期" in problem for problem in problems)
    assert any("分析师" in problem for problem in problems)
    assert any("模型" in problem for problem in problems)


@pytest.mark.unit
def test_crypto_runs_have_no_fundamentals_analyst():
    problems = _settings(ticker="BTC-USD", analysts=["market", "fundamentals"]).validate()
    assert any("基本面" in problem for problem in problems)


@pytest.mark.unit
def test_a_generic_endpoint_must_be_given():
    assert any(
        "接口地址" in problem
        for problem in _settings(llm_provider="openai_compatible", backend_url="").validate()
    )
    assert _settings(
        llm_provider="openai_compatible", backend_url="http://localhost:8000/v1"
    ).validate() == []


@pytest.mark.unit
def test_advanced_numbers_and_paths_reach_the_config(tmp_path: Path):
    settings = _settings(advanced={
        "temperature": "0.2",
        "max_tool_rounds": "5",
        "results_dir": str(tmp_path / "results"),
        "benchmark_ticker": "QQQ",
        "data_vendors": {"core_stock_apis": "alpha_vantage", "news_data": ""},
    })
    config = settings.build_config()
    assert config["temperature"] == 0.2
    assert config["max_tool_rounds"] == 5
    assert config["results_dir"] == str(tmp_path / "results")
    assert config["benchmark_ticker"] == "QQQ"
    assert config["data_vendors"]["core_stock_apis"] == "alpha_vantage"
    # The untouched category keeps the built-in chain, whatever it is.
    assert config["data_vendors"]["news_data"] == default_config.DEFAULT_CONFIG["data_vendors"]["news_data"]


@pytest.mark.unit
def test_a_bad_number_is_reported_rather_than_ignored():
    assert any("温度" in problem for problem in _settings(advanced={"temperature": "hot"}).validate())


@pytest.mark.unit
def test_too_many_tool_rounds_are_refused():
    problems = _settings(advanced={"max_tool_rounds": "60"}).validate()
    assert any("工具轮次" in problem for problem in problems)


@pytest.mark.unit
def test_a_missing_key_is_named_when_the_env_file_is_known(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    env_path = tmp_path / ".env"
    problems = _settings().validate(env_path=env_path)
    assert any("OPENAI_API_KEY" in problem for problem in problems)

    env_store.save_key("openai", "sk-test-key-1234", env_path)
    assert _settings().validate(env_path=env_path) == []


@pytest.mark.unit
def test_a_local_runtime_needs_no_key_validation(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY", raising=False)
    assert _settings(
        llm_provider="openai_compatible", backend_url="http://localhost:8000/v1"
    ).validate(env_path=tmp_path / ".env") == []


@pytest.mark.unit
def test_the_summary_names_the_run():
    rows = dict(_settings().describe())
    assert rows["服务商"] == "OpenAI"
    assert rows["快速模型"] == "gpt-6-luna"
    assert rows["研究深度"] == "中 · 3 轮辩论"
