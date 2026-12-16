"""GDELT 2.0 DOC 新闻归档（全球新闻，无需 API key）。

东财的 7×24 快讯只保留最新的一小段，无法覆盖历史分析日。GDELT 的 DOC 2.0
归档从 2017 年起可查询任意日期窗口，适合给历史运行补上全球新闻。

接口限制每 5 秒一次请求，所以这里用模块级节流器串行化请求；一次运行只发
一个（由多个配置查询合并成的 OR 查询），不会连续冲击站点。返回的
``seendate`` 仍会在客户端按 UTC 窗口过滤：接口本身偶尔会返回窗口边界附近
的文章，不能把日期判断完全交给它。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta

import requests

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import NoMarketDataError, VendorUnavailableError

logger = logging.getLogger(__name__)

_API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
_ARCHIVE_START = datetime(2017, 1, 1, tzinfo=UTC)
_MIN_INTERVAL_SECONDS = 6.0
_MAX_TERMS = 40

_LOCK = threading.Lock()
_last_request = 0.0

_STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "in", "on", "for", "to", "with",
    "by", "at", "from", "as", "is", "are", "be", "its", "it", "this", "that",
}


def _throttle() -> None:
    """GDELT 要求请求间隔至少 5 秒；跨线程保持同样的礼貌。"""
    global _last_request
    with _LOCK:
        wait = _MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


def _query() -> str:
    """把配置里的多个主题合并为一个 GDELT OR 查询。"""
    terms: list[str] = []
    for phrase in get_config().get("global_news_queries") or []:
        for token in re.split(r"[\s,;|/]+", str(phrase)):
            token = token.strip("\"'()[]{}")
            if len(token) < 2 or token.lower() in _STOPWORDS:
                continue
            terms.append(token)
    unique = list(dict.fromkeys(terms))[:_MAX_TERMS]
    return "(" + " OR ".join(unique) + ")" if unique else "(markets OR economy)"


def _window(as_of_date: str, look_back_days: int) -> tuple[datetime, datetime]:
    end = datetime.strptime(as_of_date, "%Y-%m-%d").replace(
        hour=23, minute=59, second=59, tzinfo=UTC
    )
    start = end.replace(hour=0, minute=0, second=0) - timedelta(days=int(look_back_days))
    return start, end


def _parse_time(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def _format(articles: list[dict], start: str, as_of: str) -> str:
    lines = [f"## Global Market News, from {start} to {as_of}:\n"]
    for article in articles:
        title = str(article.get("title") or "").strip()
        domain = str(article.get("domain") or "").strip()
        country = str(article.get("sourcecountry") or "").strip()
        published = _parse_time(article.get("seendate"))
        source = domain or "GDELT"
        if country:
            source = f"{source}, {country}"
        lines.append(f"### {title} (source: {source})")
        if published is not None:
            lines.append(f"Published: {published:%Y-%m-%d %H:%M} UTC")
        url = str(article.get("url") or "").strip()
        if url:
            lines.append(f"Link: {url}")
        lines.append("")
    return "\n".join(lines)


def get_global_news_archive(
    as_of_date: str,
    look_back_days: int | None = None,
    limit: int | None = None,
) -> str:
    """窗口内的全球新闻，来自 GDELT 2.0 历史归档。"""
    config = get_config()
    if look_back_days is None:
        look_back_days = config["global_news_lookback_days"]
    if limit is None:
        limit = config["global_news_article_limit"]

    start_dt, end_dt = _window(as_of_date, int(look_back_days))
    if start_dt < _ARCHIVE_START:
        raise NoMarketDataError(
            "global news", as_of_date,
            "GDELT's archive starts on 2017-01-01",
        )

    _throttle()
    try:
        response = requests.get(
            _API_URL,
            params={
                "query": _query(),
                "mode": "artlist",
                "format": "json",
                "startdatetime": start_dt.strftime("%Y%m%d%H%M%S"),
                "enddatetime": end_dt.strftime("%Y%m%d%H%M%S"),
                "maxrecords": str(min(max(int(limit) * 5, 50), 250)),
                "sort": "datedesc",
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        raise VendorUnavailableError(
            f"GDELT request failed ({status or type(exc).__name__})"
        ) from exc
    except ValueError as exc:
        raise VendorUnavailableError("GDELT returned an unreadable response") from exc

    collected: list[dict] = []
    seen: set[str] = set()
    for article in payload.get("articles") or []:
        published = _parse_time(article.get("seendate"))
        if published is None or not (start_dt <= published <= end_dt):
            continue
        title = str(article.get("title") or "").strip()
        url = str(article.get("url") or "").strip()
        key = url or title
        if not title or not key or key in seen:
            continue
        seen.add(key)
        collected.append(article)
        if len(collected) >= int(limit):
            break

    if not collected:
        raise NoMarketDataError(
            "global news", as_of_date,
            "GDELT returned no articles in the requested window",
        )
    return _format(collected, start_dt.strftime("%Y-%m-%d"), as_of_date)
