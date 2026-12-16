"""The pre-run data probe and the model-service availability check."""

from __future__ import annotations

import time

import pytest

from web import data_probe, model_probe

# -- data probe ---------------------------------------------------------------


def test_probe_passes_on_normal_price_output(monkeypatch):
    captured = {}

    def fake_route(method, symbol, start, end):
        captured.update(method=method, symbol=symbol, start=start, end=end)
        return "# Stock data for NVDA\nDate,Open,High,Low,Close,Volume\n"

    monkeypatch.setattr(data_probe, "route_to_vendor", fake_route)
    assert data_probe.probe_price_data("NVDA", "2026-12-04", {}) is None
    assert captured["method"] == "get_stock_data"
    assert captured["symbol"] == "NVDA"
    assert captured["end"] == "2026-12-04"
    assert captured["start"] < captured["end"]


def test_probe_reads_the_runs_own_config(monkeypatch):
    from tradingagents.dataflows.config import get_config

    seen = {}

    def fake_route(method, symbol, start, end):
        seen["vendors"] = get_config()["data_vendors"]["core_stock_apis"]
        return "Date,Open,High,Low,Close,Volume\n"

    monkeypatch.setattr(data_probe, "route_to_vendor", fake_route)
    config = {"data_vendors": {"core_stock_apis": "tencent"}}
    assert data_probe.probe_price_data("600519", "2026-12-04", config) is None
    assert seen["vendors"] == "tencent"


def test_probe_reports_no_data(monkeypatch):
    monkeypatch.setattr(
        data_probe, "route_to_vendor",
        lambda *args: "NO_DATA_AVAILABLE: No usable market data for 'XXXX' ...",
    )
    reason = data_probe.probe_price_data("XXXX", "2026-12-04", {})
    assert reason is not None and "没有取到" in reason


def test_probe_reports_vendor_outage(monkeypatch):
    monkeypatch.setattr(
        data_probe, "route_to_vendor",
        lambda *args: "DATA_UNAVAILABLE: no configured vendor could serve ...",
    )
    reason = data_probe.probe_price_data("NVDA", "2026-12-04", {})
    assert reason is not None and "暂时不可用" in reason


def test_probe_reports_empty_output(monkeypatch):
    monkeypatch.setattr(data_probe, "route_to_vendor", lambda *args: "   ")
    reason = data_probe.probe_price_data("NVDA", "2026-12-04", {})
    assert reason is not None and "空结果" in reason


def test_probe_reports_exceptions(monkeypatch):
    def boom(*args):
        raise RuntimeError("network down")

    monkeypatch.setattr(data_probe, "route_to_vendor", boom)
    reason = data_probe.probe_price_data("NVDA", "2026-12-04", {})
    assert reason is not None and "network down" in reason


def test_probe_times_out(monkeypatch):
    def slow(*args):
        time.sleep(0.5)
        return "Date\n"

    monkeypatch.setattr(data_probe, "route_to_vendor", slow)
    reason = data_probe.probe_price_data("NVDA", "2026-12-04", {}, timeout=0.05)
    assert reason is not None and "秒内没有响应" in reason


# -- model probe --------------------------------------------------------------


class _Answer:
    def __init__(self, content):
        self.content = content


class _OkLLM:
    def invoke(self, prompt):
        return _Answer("ok")


class _SlowLLM:
    def invoke(self, prompt):
        time.sleep(0.5)
        return _Answer("ok")


class _OkClient:
    def __init__(self, llm=None):
        self._llm = llm or _OkLLM()

    def get_llm(self):
        return self._llm


def _config(provider="openai", quick="gpt-quick", deep="gpt-deep"):
    return {"llm_provider": provider, "quick_think_llm": quick, "deep_think_llm": deep}


def test_model_probe_reports_both_tiers(monkeypatch):
    monkeypatch.setattr(
        model_probe, "create_tier_client", lambda config, tier: _OkClient()
    )
    models = model_probe.test_models(_config())
    assert [item["tier"] for item in models] == ["quick", "deep"]
    assert all(item["ok"] for item in models)
    assert models[0]["model"] == "gpt-quick"
    assert models[1]["model"] == "gpt-deep"
    assert models[0]["sample"] == "ok"
    assert isinstance(models[0]["latency_ms"], int)


def test_model_probe_surfaces_client_errors(monkeypatch):
    def broken(config, tier):
        raise ValueError(f"cannot build {tier}")

    monkeypatch.setattr(model_probe, "create_tier_client", broken)
    models = model_probe.test_models(_config())
    assert not any(item["ok"] for item in models)
    assert "cannot build quick" in models[0]["error"]
    assert "cannot build deep" in models[1]["error"]


def test_model_probe_times_out(monkeypatch):
    monkeypatch.setattr(
        model_probe, "create_tier_client",
        lambda config, tier: _OkClient(_SlowLLM()),
    )
    models = model_probe.test_models(_config(), timeout=0.05)
    assert not any(item["ok"] for item in models)
    assert all("秒内没有响应" in item["error"] for item in models)


def test_model_probe_hides_the_stored_key(monkeypatch):
    from tradingagents.llm_clients.api_key_env import get_api_key_env

    var = get_api_key_env("openai")
    assert var
    secret = "sk-test-secret-value-0123456789"
    monkeypatch.setenv(var, secret)

    def leaky(config, tier):
        raise ValueError(f"invalid api_key {secret}")

    monkeypatch.setattr(model_probe, "create_tier_client", leaky)
    models = model_probe.test_models(_config(provider="openai"))
    for item in models:
        assert secret not in item["error"]
        assert "***" in item["error"]


# -- the settings test route --------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    from web.app import create_app

    app = create_app(
        env_path=tmp_path / ".env",
        conversation_dir=tmp_path / "conversations",
        trace_dir=tmp_path / "traces",
        db_path=tmp_path / "tradingagents.db",
    )
    app.testing = True
    with app.test_client() as test_client:
        test_client.post(
            "/api/auth/register",
            json={"username": "tester", "password": "secret123"},
        )
        yield test_client


def test_settings_test_route_reports_both_models(client, monkeypatch):
    from web import app as app_module

    calls = {}

    def fake_test_models(config):
        calls["config"] = config
        return [
            {"tier": "quick", "model": config["quick_think_llm"], "ok": True,
             "latency_ms": 11, "error": "", "sample": "ok"},
            {"tier": "deep", "model": config["deep_think_llm"], "ok": True,
             "latency_ms": 22, "error": "", "sample": "ok"},
        ]

    monkeypatch.setattr(app_module, "test_models", fake_test_models)
    response = client.post("/api/settings/test", json={
        "provider": "qwen-cn",
        "quick_model": "qwen3.8-flash",
        "deep_model": "qwen3.8-max",
    })
    payload = response.get_json()
    assert payload["ok"] is True
    assert [item["tier"] for item in payload["models"]] == ["quick", "deep"]
    assert calls["config"]["llm_provider"] == "qwen-cn"
    assert calls["config"]["quick_think_llm"] == "qwen3.8-flash"
    assert "dashscope.aliyuncs.com" in calls["config"]["backend_url"]


def test_settings_test_route_rejects_bad_input(client, monkeypatch):
    from web import app as app_module

    monkeypatch.setattr(app_module, "test_models", lambda config: [])
    unknown = client.post("/api/settings/test", json={
        "provider": "banana", "quick_model": "a", "deep_model": "b",
    }).get_json()
    assert unknown["ok"] is False and "未知的模型服务商" in unknown["error"]

    missing = client.post("/api/settings/test", json={
        "provider": "qwen-cn", "quick_model": "", "deep_model": "b",
    }).get_json()
    assert missing["ok"] is False and "都必须填写" in missing["error"]

    bad_url = client.post("/api/settings/test", json={
        "provider": "qwen-cn", "quick_model": "a", "deep_model": "b",
        "backend_url": "dashscope.aliyuncs.com",
    }).get_json()
    assert bad_url["ok"] is False and "http" in bad_url["error"]
