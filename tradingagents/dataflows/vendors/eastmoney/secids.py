"""把代码解析为东财的 ``secid``（市场编号 + 代码）。

中国上市标的的解析是确定的。美股不属于代码本身的一部分，所以依次尝试
三个美股市场编号，并把答案缓存到进程级。其他一切（指数、期货、外汇、
加密货币、其他交易所）属于别的供应商，在这里报告为未配置，
让路由继续往下走，而不是当作“无数据”处理。

美股市场用 K 线端点而不是报价或列表节点来确认：在某些国内网络上那些节点会
重置连接，而 K 线路径仍在应答；而且那边给错市场编号是确定的 ``rc: 100``
加 ``data: null``，而不是一次传输失败。
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import date, timedelta

from tradingagents.dataflows.cn_market import eastmoney_secid
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)
from tradingagents.dataflows.symbols import normalize_symbol

from .common import KLINE_URLS, get_json_any

logger = logging.getLogger(__name__)

# 已上市市场会返回近期的 K 线；停牌的可能空几天，所以探针回溯一个月。
_PROBE_LOOKBACK_DAYS = 30
# 东财“没有这个 secid”的返回码：该市场没有这个代码。
_NO_SUCH_SECID = (100, 102)
_US_MARKETS = (105, 106, 107)   # 纳斯达克、纽交所、美交所
_US_SYMBOL = re.compile(r"^[A-Z][A-Z0-9]{0,6}$")

_cache: dict[str, str] = {}
_lock = threading.Lock()


def _cached(symbol: str) -> str | None:
    with _lock:
        return _cache.get(symbol)


def _remember(symbol: str, secid: str) -> None:
    with _lock:
        _cache[symbol] = secid


def _listed(secid: str) -> bool:
    """东财的 K 线端点是否服务这个 secid。"""
    today = date.today()
    payload = get_json_any(KLINE_URLS, params={
        "secid": secid,
        "fields1": "f1,f2,f3",
        "fields2": "f51",
        "klt": 101,      # 日线
        "fqt": 1,
        "beg": (today - timedelta(days=_PROBE_LOOKBACK_DAYS)).strftime("%Y%m%d"),
        "end": today.strftime("%Y%m%d"),
    })
    rc = payload.get("rc")
    if rc not in (0, None, *_NO_SUCH_SECID):
        raise VendorUnavailableError(
            f"Eastmoney kline answered rc={rc}: {payload.get('msg') or ''}"
        )
    data = payload.get("data")
    return bool(isinstance(data, dict) and data.get("klines"))


def secid_for(ticker: str) -> str:
    """``ticker`` 对应的东财 secid。

    对不服务市场抛 ``VendorNotConfiguredError``，
    对东财没有任何市场列出的代码抛 ``NoMarketDataError``。
    """
    canonical = normalize_symbol(ticker)

    chinese = eastmoney_secid(canonical)
    if chinese is not None:
        return chinese

    if not _US_SYMBOL.fullmatch(canonical):
        raise VendorNotConfiguredError(
            f"Eastmoney serves A-share, Hong Kong and US quotes, not {ticker!r}"
        )

    cached = _cached(canonical)
    if cached is not None:
        return cached

    for market in _US_MARKETS:
        secid = f"{market}.{canonical}"
        if _listed(secid):
            _remember(canonical, secid)
            return secid

    raise NoMarketDataError(ticker, canonical, "not listed in Eastmoney's US markets")
