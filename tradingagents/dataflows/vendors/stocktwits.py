"""StockTwits 公开代码消息流抓取器。

StockTwits 在 ``api.stocktwits.com/api/2/streams/symbol/{ticker}.json``
暴露按代码的消息流，无需 API key、无需 OAuth、无需注册。每条消息包含
用户标注的情绪字段（``Bullish``/``Bearish``/null）、消息正文、时间戳和发帖用户。

该函数刻意自包含：短超时、任何 HTTP 或解析失败都优雅降级，并返回字符串，
让调用 agent 无论网络请求是否成功都得到统一接口。
"""

from __future__ import annotations

import contextlib
import html
import http.client
import json
import logging
from datetime import datetime
from urllib.request import Request, urlopen

from tradingagents.dataflows.date_window import coverage_gap, in_window
from tradingagents.dataflows.symbols import crypto_base

logger = logging.getLogger(__name__)

_API = "https://api.stocktwits.com/api/2/streams/symbol/{ticker}.json"
_UA = "tradingagents/0.2 (+https://github.com/TauricResearch/TradingAgents)"


def _created_at(message) -> datetime | None:
    """解析消息的 ISO 8601 ``created_at``；缺失或格式错误时 None。"""
    raw = message.get("created_at")
    if not raw:
        return None
    with contextlib.suppress(ValueError, TypeError):
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    return None


def _within_window(messages, start_date, end_date):
    """只保留在 [start_date, end_date] 内发布的消息（点时间安全）。

    无窗口（两者均为 None）时对实时调用方原样返回列表。``created_at``
    （ISO 8601）无法解析的消息在历史窗口内会被丢弃，因为我们无法证明
    它不是 as-of 日期之后的（#1220）。
    """
    if not (start_date and end_date):
        return messages
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    return [m for m in messages if in_window(_created_at(m), start_dt, end_dt)]


def _body(message) -> str:
    """消息正文；API 返回的是 HTML 转义形式（``&amp;``、``&#39;``）。"""
    return html.unescape(message.get("body") or "")


def _stocktwits_symbol(ticker: str) -> str:
    """把加密对映射到 StockTwits 的 ``<BASE>.X`` 约定。

    StockTwits 用 ``BTC.X`` 列出加密货币（Yahoo 的 ``BTC-USD`` 写法会 404），
    所以任何加密代码都解析为基础币种加 ``.X``；其他代码原样转大写。
    """
    base = crypto_base(ticker)
    return f"{base}.X" if base else ticker.strip().upper()


def fetch_stocktwits_messages(
    ticker: str,
    limit: int = 30,
    timeout: float = 10.0,
    start_date: str | None = None,
    end_date: str | None = None,
    screen=None,
) -> str:
    """抓取 ``ticker`` 的近期 StockTwits 消息，返回可直接注入 prompt 的
    格式化纯文本块。

    给定 ``start_date``/``end_date``（yyyy-mm-dd）时，消息会被裁剪到该窗口，
    历史运行绝不会看到今天的闲聊（#1220）。公开消息流只提供近期消息，
    所以到达不了的窗口会报告为不可用，而不是沉默。

    给定 ``screen`` 时，它接收消息正文，返回逐条保留标记和置于块首的备注行。

    端点不可达、代码没有消息或响应结构异常时返回占位字符串——
    调用方永远不必特判 None 或异常。
    """
    url = _API.format(ticker=_stocktwits_symbol(ticker))
    req = Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
        # OSError 覆盖 URLError/TimeoutError/连接重置；HTTPException
        # 覆盖分块传输错误（IncompleteRead/BadStatusLine，#1024）。
        logger.warning("StockTwits fetch failed for %s: %s", ticker, exc)
        return f"<stocktwits unavailable: {type(exc).__name__}>"

    fetched = data.get("messages", []) if isinstance(data, dict) else []
    messages = _within_window(fetched, start_date, end_date)
    if not messages:
        if start_date and end_date:
            gap = coverage_gap(
                (_created_at(m) for m in fetched), start_date, end_date,
                "StockTwits", f"messages about ${ticker.upper()}",
            )
            return gap or (
                f"<no StockTwits messages for ${ticker.upper()} within "
                f"{start_date}..{end_date}>"
            )
        return f"<no StockTwits messages found for ${ticker.upper()}>"

    note = ""
    if screen:
        keep, note = screen([_body(m) for m in messages])
        screened = len(messages)
        messages = [m for m, kept in zip(messages, keep, strict=True) if kept]
        if not messages:
            return f"{note}\n\n<none of the {screened} StockTwits messages is about ${ticker.upper()}>"

    lines = []
    bullish = bearish = unlabeled = 0
    for m in messages[:limit]:
        created = m.get("created_at", "")
        user = (m.get("user") or {}).get("username", "?")
        entities = m.get("entities") or {}
        sentiment_obj = entities.get("sentiment") or {}
        sentiment = sentiment_obj.get("basic") if isinstance(sentiment_obj, dict) else None
        body = _body(m).replace("\n", " ").strip()
        if len(body) > 280:
            body = body[:280] + "…"

        if sentiment == "Bullish":
            bullish += 1
            tag = "Bullish"
        elif sentiment == "Bearish":
            bearish += 1
            tag = "Bearish"
        else:
            unlabeled += 1
            tag = "no-label"
        lines.append(f"[{created} · @{user} · {tag}] {body}")

    total = bullish + bearish + unlabeled
    bull_pct = round(100 * bullish / total) if total else 0
    bear_pct = round(100 * bearish / total) if total else 0
    summary = (
        f"Bullish: {bullish} ({bull_pct}%) · "
        f"Bearish: {bearish} ({bear_pct}%) · "
        f"Unlabeled: {unlabeled} · "
        f"Total: {total} most-recent messages"
    )
    return (f"{note}\n\n" if note else "") + summary + "\n\n" + "\n".join(lines)
