"""每个 Yahoo 请求共用的部分：重试、失败或空应答如何报告，以及价格如何输出。"""

import logging
import time
import urllib.parse
from datetime import datetime

import pandas as pd
import requests
import yfinance as yf
from yfinance.exceptions import YFPricesMissingError, YFRateLimitError

from tradingagents.dataflows.errors import NoMarketDataError, VendorUnavailableError
from tradingagents.dataflows.formatting import price_text
from tradingagents.dataflows.net import vendor_reachable

logger = logging.getLogger(__name__)

YAHOO_HOST = "https://query2.finance.yahoo.com"
CHART_URL = f"{YAHOO_HOST}/v8/finance/chart/{{symbol}}"

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

__all__ = ["YAHOO_HOST", "chart_history", "price_text", "raise_for_empty", "yf_retry"]


def raise_for_empty(symbol: str, canonical: str, what: str) -> None:
    """把 Yahoo 的空应答报告为“无数据”；如果实为故障则报告为供应商不可用。

    Yahoo 不可达时返回的空应答并不是关于该代码的答案，所以在说
    “该代码没有 {what}”之前先探测主机是否可达。
    """
    if not vendor_reachable(YAHOO_HOST):
        raise VendorUnavailableError(f"Yahoo Finance is unreachable; no {what} was retrieved")
    raise NoMarketDataError(symbol, canonical, f"no {what}")


# yfinance 对部分失败请求返回空结果，而没人核实过代码时这就读作“无数据”；
# 让它抛异常后，失败就能被当作失败报告。
yf.config.debug.hide_exceptions = False


def _answered_empty(exc: Exception) -> bool:
    """判断 Yahoo 是否明确回答“没有这个”：无此代码（HTTP 404），或价格窗口内没有任何价格。

    yfinance 对这种应答抛 YFPricesMissingError，但对真正的错误应答（错误状态码，
    或 Yahoo 描述了一次失败）也抛同一个异常，所以只有“无价格的图表”或
    “Yahoo 明说数据不存在”才算数。
    缺少时区不是有效应答：yfinance 对查找失败也是这么报的。
    """
    if isinstance(exc, YFPricesMissingError):
        reason = exc.yahoo_reason
        return "status_code" not in (exc.debug_info or "") and (
            reason is None or reason.startswith("Data doesn't exist"))
    return getattr(getattr(exc, "response", None), "status_code", None) == 404


def yf_retry(func, max_retries=3, base_delay=2.0):
    """执行一次 yfinance 调用，遇到限流按指数退避重试。

    yfinance 在 HTTP 429 时抛 YFRateLimitError 但内部不重试，所以由这个包装器重试。
    重试耗尽的限流，或其他任何异常，都抛为 VendorUnavailableError：
    它在传输中失败，并不说明该代码如何。Yahoo 明确回答“没有这个代码”时
    返回 None，即空应答。``func`` 应自行构造 Ticker 并直接发请求：
    Ticker 会把失败的 ``info`` 拉取记为已完成，再问同一个只会读到空档案。
    """
    for attempt in range(max_retries + 1):
        try:
            return func()
        except YFRateLimitError as exc:
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                logger.warning(f"Yahoo Finance rate limited, retrying in {delay:.0f}s (attempt {attempt + 1}/{max_retries})")
                time.sleep(delay)
            else:
                raise VendorUnavailableError(
                    f"Yahoo Finance rate limited after {max_retries} retries: {exc}"
                ) from exc
        except Exception as exc:
            if _answered_empty(exc):
                return None
            raise VendorUnavailableError(f"Yahoo Finance request failed: {type(exc).__name__}") from exc


def chart_history(
    canonical: str,
    start_date: str,
    end_date: str,
    auto_adjust: bool = True,
) -> pd.DataFrame | None:
    """直接从 Yahoo 图表接口取 OHLCV，绕开被限流的 yfinance 会话。

    yfinance 1.8 会用同一会话与 crumb 发所有请求，一旦按 IP 限流（HTTP 429）
    连行情一起失败；而 ``/v8/finance/chart`` 用普通浏览器式请求仍然应答 200，
    是同一份底层数据。返回的帧与 ``Ticker.history(auto_adjust=True)`` 形状一致
    （``Date`` 索引 + Open/High/Low/Close/Volume），按需把 OHLC 乘上复权因子。

    Yahoo 明确回答“没有这个代码”时返回 ``None``；传输失败抛
    ``VendorUnavailableError``。``end_date`` 按包含处理。
    """
    symbol = urllib.parse.quote(canonical, safe="")
    period1 = int(datetime.strptime(start_date, "%Y-%m-%d").timestamp())
    period2 = int(datetime.strptime(end_date, "%Y-%m-%d").timestamp()) + 86_400
    try:
        response = requests.get(
            CHART_URL.format(symbol=symbol),
            params={
                "period1": period1,
                "period2": period2,
                "interval": "1d",
                "events": "div,splits",
                "includeAdjustedClose": "true",
            },
            headers={"User-Agent": _BROWSER_UA},
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
    except ValueError as exc:
        raise VendorUnavailableError("Yahoo chart answered with non-JSON content") from exc
    except requests.RequestException as exc:
        raise VendorUnavailableError(
            f"Yahoo chart request failed: {type(exc).__name__}"
        ) from exc

    chart = payload.get("chart") if isinstance(payload, dict) else None
    results = (chart or {}).get("result")
    if not results:
        return None
    result = results[0]
    timestamps = result.get("timestamp") or []
    quotes = (result.get("indicators") or {}).get("quote") or [{}]
    quote = quotes[0] if quotes else {}
    if not timestamps or not quote:
        return None

    index = pd.to_datetime(timestamps, unit="s", utc=True).tz_convert("UTC").normalize()
    index = index.tz_localize(None)
    index.name = "Date"
    frame = pd.DataFrame({
        "Open": quote.get("open"),
        "High": quote.get("high"),
        "Low": quote.get("low"),
        "Close": quote.get("close"),
        "Volume": quote.get("volume"),
    }, index=index)
    frame = frame.apply(pd.to_numeric, errors="coerce").dropna(subset=["Close"])
    if frame.empty:
        return None

    adjusted = (result.get("indicators") or {}).get("adjclose") or [{}]
    adj_close = adjusted[0].get("adjclose") if adjusted else None
    if auto_adjust and adj_close and len(adj_close) == len(index):
        adj = pd.Series(pd.to_numeric(pd.Series(adj_close), errors="coerce").to_numpy(), index=index)
        factor = (adj / frame["Close"]).replace(
            [float("inf"), float("-inf")], float("nan")
        ).fillna(1.0)
        for column in ("Open", "High", "Low", "Close"):
            frame[column] = frame[column] * factor
        frame["Adj Close"] = adj.reindex(frame.index)

    frame["Volume"] = frame["Volume"].fillna(0.0)
    return frame
