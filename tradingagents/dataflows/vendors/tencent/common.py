"""腾讯公开 kline 端点的唯一 HTTP 客户端。

该端点返回 JSON，无需 key。一次重置会短暂重试，持续失败后同一主机
会被短暂冷却，避免一次运行在后续每次调用上重复付出重试延迟。
"""

from __future__ import annotations

import threading
import time

import requests

from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.net import vendor_proxies

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

_LOCK = threading.Lock()
_MIN_INTERVAL_SECONDS = 0.2
_last_request = 0.0
_SESSION = requests.Session()

# 腾讯从境内应答，默认直连：系统级代理反而可能让请求被出口节点重置。
# 需要时可设置 TRADINGAGENTS_TENCENT_PROXY，或与东财共用 TRADINGAGENTS_CN_PROXY。
TENCENT_PROXY_ENV = "TRADINGAGENTS_TENCENT_PROXY"


def _proxies() -> dict:
    """腾讯请求要用的代理：默认直连，可单独覆盖或共用 CN 代理。"""
    return vendor_proxies(TENCENT_PROXY_ENV)


def _throttle() -> None:
    global _last_request
    with _LOCK:
        wait = _MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


def get_text(url: str, params: dict | None = None, timeout: float = 10.0) -> str:
    delays = (0.5, 1.5)
    last_error: Exception | None = None
    for attempt in range(len(delays) + 1):
        _throttle()
        try:
            response = _SESSION.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT, "Referer": "https://gu.qq.com/"},
                timeout=timeout,
                proxies=_proxies(),
            )
            if response.status_code >= 500:
                last_error = VendorUnavailableError(
                    f"Tencent answered HTTP {response.status_code}"
                )
            else:
                response.raise_for_status()
                return response.text
        except requests.RequestException as exc:
            last_error = VendorUnavailableError(f"Tencent request failed: {type(exc).__name__}")
            last_error.__cause__ = exc
        if attempt < len(delays):
            time.sleep(delays[attempt])
    raise last_error or VendorUnavailableError("Tencent request failed")


def get_json(url: str, params: dict | None = None, timeout: float = 10.0) -> dict:
    text = get_text(url, params=params, timeout=timeout)
    import json

    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise VendorUnavailableError("Tencent answered with malformed JSON") from exc
    if not isinstance(payload, dict):
        raise VendorUnavailableError("Tencent answered with an unexpected JSON shape")
    return payload
