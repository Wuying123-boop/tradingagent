"""每个东财请求共用的部分：客户端、礼貌策略和错误。

东财的报价、K 线和快讯端点都是免 key 的公开 JSON(P) 服务。它们没有文档，
所以一个形状变化的响应或传输失败的请求，都报告为该供应商不可用
（路由可能试下一家），而绝不当作关于标的的事实。
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse

import requests

from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.net import vendor_proxies

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# 分析师是并行运行的，所以可能同时有多个工具在问东财。
# 一次一个请求、中间留一点间隔，让本应用保持礼貌。
_LOCK = threading.Lock()
_MIN_INTERVAL_SECONDS = 0.2
_last_request = 0.0

# 所有东财调用共用一个长连接会话：减少握手，而且站点看到的是正常的
# 浏览器式客户端，而不是每行数据一个新连接。
_SESSION = requests.Session()

# 东财从境内应答，默认直连：运行机器的系统级 HTTPS_PROXY 一旦把东财的请求
# 也带出去，反而会被出口节点重置。需要代理的网络（例如某些出口对
# push2/push2his 做重置）可以设置 TRADINGAGENTS_EASTMONEY_PROXY，或共用
# TRADINGAGENTS_CN_PROXY，只影响境内供应商。
EASTMONEY_PROXY_ENV = "TRADINGAGENTS_EASTMONEY_PROXY"


def _proxies() -> dict:
    """东财请求要用的代理：默认直连，可单独覆盖或共用 CN 代理。"""
    return vendor_proxies(EASTMONEY_PROXY_ENV)

# K 线主机在限流一批突发请求时会关闭连接。持续失败后，该主机会被跳过一分钟，
# 让后续工具立即降级到下一家供应商，而不是各自重复付出重试延迟。
_COOLDOWN_SECONDS = 60.0
_cooldown_until: dict[str, float] = {}


# 历史 K 线端点。裸的 push2his 主机在某些国内网络会解析到重置该路径的节点，
# 而它的编号镜像能服务，所以两个都试，一个坏 CDN 节点不会拖垮整个供应商。
# push2 自己的 kline 路径会返回 200 但没有行（它服务报价，不服务历史）。
KLINE_URLS = (
    "https://push2his.eastmoney.com/api/qt/stock/kline/get",
    "https://92.push2his.eastmoney.com/api/qt/stock/kline/get",
)


def _host(url: str) -> str:
    return urllib.parse.urlparse(url).netloc


def reset_cooldowns() -> None:
    """忘掉所有主机冷却（供测试用；长时间运行的应用从不需要）。"""
    _cooldown_until.clear()


def _throttle() -> None:
    global _last_request
    with _LOCK:
        wait = _MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


def _headers(referer: str = "https://quote.eastmoney.com/") -> dict:
    return {"User-Agent": USER_AGENT, "Referer": referer}


def get_text(url: str, params: dict | None = None, timeout: float = 10.0,
             referer: str = "https://quote.eastmoney.com/") -> str:
    """一次 GET，返回文本；任何传输失败都是该供应商不可用。

    重置或超时后会以递增的暂停重试：该端点用断连来限流突发请求，
    一次运行的那几次调用应该能爬过去，而不是第一次抖动就把供应商
    从链上摘掉。
    """
    delays = (0.8, 2.0)
    host = _host(url)
    if time.monotonic() < _cooldown_until.get(host, 0.0):
        raise VendorUnavailableError(
            f"Eastmoney {host} is cooling down after repeated failures"
        )
    last_error: Exception | None = None
    for attempt in range(len(delays) + 1):
        _throttle()
        try:
            response = _SESSION.get(
                url, params=params, headers=_headers(referer), timeout=timeout,
                proxies=_proxies(),
            )
            if response.status_code >= 500:
                last_error = VendorUnavailableError(
                    f"Eastmoney answered HTTP {response.status_code}"
                )
            else:
                response.raise_for_status()
                _cooldown_until.pop(host, None)
                return response.text
        except requests.RequestException as exc:
            last_error = VendorUnavailableError(f"Eastmoney request failed: {type(exc).__name__}")
            last_error.__cause__ = exc
        if attempt < len(delays):
            logger.warning(
                "Eastmoney request failed (%s); retrying in %.1fs.",
                type(last_error).__name__, delays[attempt],
            )
            time.sleep(delays[attempt])
    _cooldown_until[host] = time.monotonic() + _COOLDOWN_SECONDS
    raise last_error or VendorUnavailableError("Eastmoney request failed")


def get_json(url: str, params: dict | None = None, timeout: float = 10.0,
             referer: str = "https://quote.eastmoney.com/") -> dict:
    """一次 GET，解码为 JSON；变化或非 JSON 的应答都算不可用。"""
    text = get_text(url, params=params, timeout=timeout, referer=referer)
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise VendorUnavailableError("Eastmoney answered with non-JSON content") from exc
    if not isinstance(payload, dict):
        raise VendorUnavailableError("Eastmoney answered with an unexpected JSON shape")
    return payload


def get_json_any(urls: tuple[str, ...], params: dict | None = None, timeout: float = 10.0,
                 referer: str = "https://quote.eastmoney.com/") -> dict:
    """``urls`` 中第一个应答的那个，因此一个重置的节点拖不垮供应商。

    东财裸的 push2/push2his 主机会随网络解析到不同 CDN 节点：在某些国内连接上
    一个节点重置某路径，而兄弟主机却服务它（编号镜像 ``92.push2his``，
    或者 push2 拒绝报价时改用 push2his）。因此每个数据端点都在这里列出
    可达镜像，并按顺序下降；处于冷却中的主机会被 ``get_text`` 跳过，
    不再重复付出重试延迟。
    """
    last_error: VendorUnavailableError | None = None
    for url in urls:
        try:
            return get_json(url, params=params, timeout=timeout, referer=referer)
        except VendorUnavailableError as exc:
            last_error = exc
            continue
    raise last_error or VendorUnavailableError("Eastmoney request failed")
