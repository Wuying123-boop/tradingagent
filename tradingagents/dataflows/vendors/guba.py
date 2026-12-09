"""东方财富股吧：A 股散户社区的情绪来源。

Reddit 的匿名搜索端点在多数国内网络被 WAF 屏蔽（403/404），而股吧才是 A 股
散户讨论的实际集散地。这里解析股吧列表页内嵌的 ``var article_list=...``
JSON（不抓页面结构），返回标题、发布时间、阅读数与评论数。

与 Reddit 一样优雅降级：抓取失败返回明确的占位说明，绝不报告为“没人讨论”。
股吧只服务 A 股，港股/美股返回 None，由调用方决定是否使用。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import requests

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.date_window import in_window
from tradingagents.dataflows.symbols import normalize_symbol

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
LIST_URL = "https://guba.eastmoney.com/list,{code}.html"
_ARTICLE_LIST = re.compile(r"var article_list=(\{.*?\});", re.S)
_BEIJING = timezone(timedelta(hours=8))


def guba_code(ticker: str) -> str | None:
    """A 股代码；其它市场返回 None（股吧没有对应的讨论板）。"""
    canonical = normalize_symbol(ticker)
    listing = cn_listing(canonical)
    if listing is None or listing[0] not in ("sh", "sz"):
        return None
    return listing[1]


def _parse_articles(html: str) -> list[dict]:
    match = _ARTICLE_LIST.search(html)
    if match is None:
        return []
    try:
        payload = json.loads(match.group(1))
    except ValueError:
        return []
    articles = payload.get("re") if isinstance(payload, dict) else None
    return articles if isinstance(articles, list) else []


def _posted_at(post: dict) -> datetime | None:
    text = post.get("post_publish_time")
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=_BEIJING)
        except ValueError:
            continue
    return None


def fetch_guba_posts(
    ticker: str,
    *,
    limit: int = 20,
    timeout: float = 10.0,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    """抓取股吧里提及 ``ticker`` 的近期帖子，返回可注入提示的纯文本块。"""
    code = guba_code(ticker)
    if code is None:
        return f"<Guba not applicable: {ticker} is not an A-share ticker>"

    try:
        response = requests.get(
            LIST_URL.format(code=code),
            headers={"User-Agent": _USER_AGENT, "Referer": "https://guba.eastmoney.com/"},
            timeout=timeout,
        )
        response.raise_for_status()
        html = response.content.decode("utf-8", errors="replace")
    except requests.RequestException as exc:
        return (
            f"<Guba unavailable: fetch failed ({type(exc).__name__}); "
            "this is not an absence of discussion>"
        )

    posts = _parse_articles(html)
    if not posts:
        return "<Guba unavailable: page carried no article list; this is not an absence of discussion>"

    if start_date and end_date:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        posts = [
            post for post in posts
            if (posted := _posted_at(post)) is not None and in_window(posted, start_dt, end_dt)
        ]
    posts = posts[:limit]
    if not posts:
        return f"<no Guba posts about {ticker} within {start_date}..{end_date}>"

    lines = [f"东方财富股吧 · {len(posts)} recent posts mentioning {ticker}:"]
    for post in posts:
        posted = _posted_at(post)
        stamp = posted.astimezone(_BEIJING).strftime("%Y-%m-%d %H:%M") if posted else "?"
        title = str(post.get("post_title") or "").strip()
        lines.append(
            f"  [{stamp}] {title} "
            f"(阅读 {post.get('post_click_count', 0)}, 评论 {post.get('post_comment_count', 0)})"
        )
    return "\n".join(lines)
