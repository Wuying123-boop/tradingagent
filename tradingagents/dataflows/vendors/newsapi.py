"""NewsAPI 全球新闻归档（需要 ``NEWSAPI_API_KEY``）。

与 GDELT 一样，NewsAPI 的 ``everything`` 端点支持按日期窗口查询历史新闻，
适合补上东财快讯覆盖不到的历史分析日。key 从环境变量读取；没有 key 时
报告自己未配置，让路由跳过它。免费套餐只允许查询最近一个月，超出范围时
接口会返回错误，这里如实转成“没有可用数据”，不会伪造新闻。
"""

from __future__ import annotations

import logging
import os
import re
from datetime import UTC, datetime, timedelta

import requests

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)

logger = logging.getLogger(__name__)

_API_URL = "https://newsapi.org/v2/everything"
_API_KEY_ENV = "NEWSAPI_API_KEY"
_MAX_TERMS = 40

_STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "in", "on", "for", "to", "with",
    "by", "at", "from", "as", "is", "are", "be", "its", "it", "this", "that",
}


def _api_key() -> str:
    key = os.getenv(_API_KEY_ENV, "").strip()
    if not key:
        raise VendorNotConfiguredError(
            f"NewsAPI needs {_API_KEY_ENV}; add it to .env to enable this source"
        )
    return key


def _query() -> str:
    terms: list[str] = []
    for phrase in get_config().get("global_news_queries") or []:
        for token in re.split(r"[\s,;|/]+", str(phrase)):
            token = token.strip("\"'()[]{}")
            if len(token) < 2 or token.lower() in _STOPWORDS:
                continue
            terms.append(token)
    unique = list(dict.fromkeys(terms))[:_MAX_TERMS]
    return " OR ".join(unique) if unique else "markets OR economy"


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
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _format(articles: list[dict], start: str, as_of: str) -> str:
    lines = [f"## Global Market News, from {start} to {as_of}:\n"]
    for article in articles:
        title = str(article.get("title") or "").strip()
        publisher = str((article.get("source") or {}).get("name") or "").strip()
        published = _parse_time(article.get("publishedAt"))
        source = publisher or "NewsAPI"
        lines.append(f"### {title} (source: {source})")
        if published is not None:
            lines.append(f"Published: {published:%Y-%m-%d %H:%M} UTC")
        url = str(article.get("url") or "").strip()
        if url:
            lines.append(f"Link: {url}")
        description = str(article.get("description") or "").strip()
        if description:
            lines.append(description)
        lines.append("")
    return "\n".join(lines)


def _raise_api_error(payload: dict, as_of_date: str) -> None:
    code = str(payload.get("code") or "")
    message = str(payload.get("message") or "NewsAPI returned an error")
    if code in {"apiKeyMissing", "apiKeyInvalid", "apiKeyDisabled", "apiKeyExhausted"}:
        raise VendorNotConfiguredError(f"NewsAPI: {message}")
    if code in {"parameterInvalid", "parametersMissing"}:
        # 免费套餐不允许查询一个月以前的窗口；这不是“没有新闻”。
        raise NoMarketDataError("global news", as_of_date, f"NewsAPI: {message}")
    raise VendorUnavailableError(f"NewsAPI: {message}")


def get_global_news_archive(
    as_of_date: str,
    look_back_days: int | None = None,
    limit: int | None = None,
) -> str:
    """窗口内的全球新闻，来自 NewsAPI 的 ``everything`` 归档。"""
    config = get_config()
    if look_back_days is None:
        look_back_days = config["global_news_lookback_days"]
    if limit is None:
        limit = config["global_news_article_limit"]

    key = _api_key()
    start_dt, end_dt = _window(as_of_date, int(look_back_days))
    page_size = min(max(int(limit), 1), 100)

    try:
        response = requests.get(
            _API_URL,
            params={
                "q": _query(),
                "from": start_dt.strftime("%Y-%m-%d"),
                "to": end_dt.strftime("%Y-%m-%d"),
                "sortBy": "publishedAt",
                "pageSize": str(page_size),
            },
            headers={"X-Api-Key": key},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        raise VendorUnavailableError(
            f"NewsAPI request failed ({status or type(exc).__name__})"
        ) from exc
    except ValueError as exc:
        raise VendorUnavailableError("NewsAPI returned an unreadable response") from exc

    if payload.get("status") != "ok":
        _raise_api_error(payload, as_of_date)

    collected: list[dict] = []
    seen: set[str] = set()
    for article in payload.get("articles") or []:
        published = _parse_time(article.get("publishedAt"))
        if published is None or not (start_dt <= published <= end_dt):
            continue
        title = str(article.get("title") or "").strip()
        url = str(article.get("url") or "").strip()
        key_text = url or title
        if not title or not key_text or key_text in seen:
            continue
        seen.add(key_text)
        collected.append(article)
        if len(collected) >= page_size:
            break

    if not collected:
        return (
            f"## Global Market News, from {start_dt:%Y-%m-%d} to {as_of_date}:\n\n"
            "No global news found in NewsAPI's archive for this window."
        )
    return _format(collected, start_dt.strftime("%Y-%m-%d"), as_of_date)
