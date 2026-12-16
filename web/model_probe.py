"""A one-shot availability check for the configured model service.

The settings drawer's 测试连接 button asks both tiers to answer a tiny prompt
through the very clients a run would build. Each call is bounded so a hung
endpoint reports a timeout instead of freezing the drawer; failures come back
as short strings, never raised, and API keys never appear in the reply.
"""

from __future__ import annotations

import logging
import os
import threading
import time

from tradingagents.llm_clients.api_key_env import get_api_key_env
from tradingagents.llm_clients.factory import create_tier_client

log = logging.getLogger(__name__)

MODEL_TEST_TIMEOUT = 30.0
_MODEL_TEST_PROMPT = "Reply with the single word: ok"
_TIERS = (("quick", "快速"), ("deep", "深度"))


def _scrub(text: str, provider: str) -> str:
    """Hide this provider's stored key if a client error echoes it."""
    try:
        var = get_api_key_env(provider)
    except Exception:
        return text
    value = os.environ.get(var) if var else None
    if value and len(value) >= 8 and value in text:
        text = text.replace(value, "***")
    return text


def _test_one(config: dict, tier: str, timeout: float) -> dict:
    model = str(config.get(f"{tier}_think_llm") or "")
    entry = {"tier": tier, "model": model, "ok": False,
             "latency_ms": None, "error": "", "sample": ""}
    result: dict = {}

    def work() -> None:
        try:
            llm = create_tier_client(config, tier).get_llm()
            result["answer"] = llm.invoke(_MODEL_TEST_PROMPT)
        except Exception as exc:
            result["error"] = exc

    started = time.monotonic()
    worker = threading.Thread(target=work, daemon=True, name=f"ta-web-model-test-{tier}")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        entry["error"] = f"{timeout:.0f} 秒内没有响应"
        return entry
    entry["latency_ms"] = round((time.monotonic() - started) * 1000)

    error = result.get("error")
    if error is not None:
        provider = str(config.get("llm_provider") or "")
        entry["error"] = _scrub(str(error), provider) or "未知错误"
        log.warning("model test (%s %s) failed: %s", tier, model, error)
        return entry

    answer = result.get("answer")
    text = getattr(answer, "content", answer)
    if isinstance(text, list):
        text = "".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part)
            for part in text
        )
    entry["ok"] = True
    entry["sample"] = str(text or "").strip()[:80]
    return entry


def test_models(config: dict, timeout: float = MODEL_TEST_TIMEOUT) -> list[dict]:
    """One entry per tier; both tiers are tried concurrently."""
    results: dict[str, dict] = {}
    threads = []
    for tier, _label in _TIERS:
        thread = threading.Thread(
            target=lambda t=tier: results.setdefault(t, _test_one(config, t, timeout)),
            daemon=True, name=f"ta-web-model-test-run-{tier}",
        )
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join(timeout + 5)
    entries = []
    for tier, _label in _TIERS:
        entries.append(results.get(tier) or {
            "tier": tier,
            "model": str(config.get(f"{tier}_think_llm") or ""),
            "ok": False,
            "latency_ms": None,
            "error": "测试未完成",
            "sample": "",
        })
    return entries
