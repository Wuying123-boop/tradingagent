"""各供应商共用的 HTTP 辅助函数。"""

import os

import requests

# 默认直连：境内供应商（东财、腾讯）从境内应答，系统级代理反而可能让请求
# 被出口节点重置。需要时按下文的优先级显式开启。
DIRECT_PROXIES = {"http": None, "https": None}

# 所有境内行情供应商共用的代理开关；单个供应商可以覆盖它。
CN_PROXY_ENV = "TRADINGAGENTS_CN_PROXY"
_DIRECT_KEYWORDS = ("direct", "none", "off")


def vendor_proxies(specific_env: str, shared_env: str = CN_PROXY_ENV) -> dict:
    """一家境内供应商要用的代理，默认直连。

    优先级：``specific_env``（如 ``TRADINGAGENTS_EASTMONEY_PROXY``）→
    ``shared_env``（``TRADINGAGENTS_CN_PROXY``）→ 直连。任一值为
    ``direct`` / ``none`` / ``off`` 时强制直连，所以可以只给某一家关掉代理。
    代理只影响调用它的供应商，境外源仍用自己的客户端。
    """
    raw = os.environ.get(specific_env)
    if raw is None:
        raw = os.environ.get(shared_env, "")
    value = raw.strip()
    if not value or value.lower() in _DIRECT_KEYWORDS:
        return dict(DIRECT_PROXIES)
    return {"http": value, "https": value}


def get_scrubbed(url: str, *, params: dict, timeout: float, secret: str, passthrough=()):
    """``requests.get`` 加 ``raise_for_status``，并把 ``secret`` 从错误中抹掉。

    用查询参数鉴权的供应商会把 key 放进 URL，而 requests 会在 HTTP、连接和
    超时错误里引用完整 URL，因此任何记录这些错误的日志或调用栈都会带上 key
    （#1324）。这里把 requests 错误重新抛为同一类型，替换掉 key 且不附加任何
    东西：不挂 request、不挂 response（两者都存着 URL），也不挂异常链，
    所以在 ``except`` 块之外重新抛出。
    ``passthrough`` 中的状态码原样返回，交由调用方处理。
    """
    try:
        response = requests.get(url, params=params, timeout=timeout)
        if response.status_code not in passthrough:
            response.raise_for_status()
        return response
    except requests.RequestException as exc:
        error = type(exc)(str(exc).replace(secret, "***")) if secret else exc
    raise error


def vendor_reachable(url: str, timeout: float = 5.0) -> bool:
    """供应商到底能不能应答，用于区分“没数据”和“服务中断”。

    若客户端用返回空结果而不是抛异常，这两种情况就无法区分。
    仅在结果为空时调用。
    """
    try:
        requests.head(url, timeout=timeout, allow_redirects=True)
        return True
    except requests.RequestException:
        return False
