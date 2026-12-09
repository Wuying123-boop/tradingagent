"""抓取 Reddit 上针对特定 ticker 讨论帖的搜索器。

读取 Reddit 公开的 Atom/RSS 搜索信息源，把全部 subreddit 合并到一次请求里搜索。
JSON 搜索端点对匿名客户端被 WAF 屏蔽（``HTTP 403``，#862），所以 RSS 是唯一路径；
它不携带分数或评论数。遇到 429 时退避一次，遵循 ``Retry-After``。

失败抓取会报告为 ``<unavailable>``，绝不报告为“没有找到帖子”：
这是两种不同的主张，把限流的抓取当成沉默，等于给情绪分析师一个
从未观测到的信号（#1295）。

无需 API key。返回可直接注入 prompt 的格式化纯文本块，并且优雅降级——
返回占位字符串而不抛异常，调用方无需特判缺失数据。
"""

from __future__ import annotations

import html
import http.client
import logging
import random
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tradingagents.dataflows.date_window import coverage_gap, in_window
from tradingagents.dataflows.symbols import crypto_base

logger = logging.getLogger(__name__)


def _within_window(posts, start_date, end_date):
    """只保留在 [start_date, end_date] 内发布的帖子（点时间安全）。

    无窗口（两者均为 None）时对实时调用方原样返回列表。没有 ``created_utc``
    epoch 的帖子在历史窗口内会被丢弃（#1220）。
    """
    if not (start_date and end_date):
        return posts
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    return [p for p in posts if in_window(_posted_at(p), start_dt, end_dt)]


def _posted_at(post) -> datetime | None:
    """帖子的 ``created_utc`` epoch 转为 UTC datetime，缺失时 None。"""
    ts = post.get("created_utc")
    return datetime.fromtimestamp(ts, tz=UTC) if ts else None


def _coverage_dates(posts) -> list:
    """限定信息源覆盖范围的日期。搜索只限最近一周（``t=week``），
    所以即使什么都没返回，回溯起点也能界定范围；一整页可能截掉了更早的匹配，
    那时只有帖子自身能界定。"""
    dates = [_posted_at(p) for p in posts]
    if len(posts) < _FEED_PAGE:
        dates.append(datetime.now(UTC) - _SEARCH_LOOKBACK)
    return dates


_RSS = "https://www.reddit.com/r/{sub}/search.rss?{qs}"
# 描述性、可识别的 User-Agent（遵循 Reddit 的 API 礼仪）。Reddit 会屏蔽
# 裸的 "Mozilla/5.0" 或 "curl/…" 等通用/匿名 token，但在两个端点上
# 都服务这一个；即使 JSON 搜索端点返回 403，RSS 信息源也接受它，
# 因而不需伪造浏览器。
_UA = "tradingagents/0.2 (+https://github.com/TauricResearch/TradingAgents)"
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}

# 默认 subreddit，大致按对具体 ticker 讨论的信号密度排序。
# wallstreetbets 量最大但噪声最多；stocks / investing 更克制。调用方可覆盖。
DEFAULT_SUBREDDITS = ("wallstreetbets", "stocks", "investing")

# 加密货币在加密社区讨论，某个币自己的 subreddit 承载了其中大部分；
# 上面的股票 subreddit 几乎不提。
CRYPTO_SUBREDDITS = ("CryptoCurrency", "CryptoMarkets")
_COIN_SUBREDDITS = {"BTC": "Bitcoin", "ETH": "ethereum", "SOL": "solana"}


def subreddits_for(ticker: str) -> tuple[str, ...]:
    """为 ``ticker`` 搜索的 subreddit：加密对返回加密社区。"""
    base = crypto_base(ticker)
    if not base:
        return DEFAULT_SUBREDDITS
    coin = _COIN_SUBREDDITS.get(base)
    return ((coin,) if coin else ()) + CRYPTO_SUBREDDITS

# Reddit 的最大页大小。默认 subreddit 下某 ticker 一周的帖子能轻松装进一页，
# 这样高流量的 subreddit 不会在合并搜索中把其他挤掉。
_FEED_PAGE = 100
_SCREEN_CHARS = 1000   # 送去筛选的帖子标题+正文长度


_SEARCH_LOOKBACK = timedelta(days=7)  # 与下面的 t=week 对应


def _search_qs(ticker: str, limit: int) -> str:
    return urlencode({
        "q": ticker,
        "restrict_sr": "on",
        "sort": "new",
        "t": "week",  # 最近 7 天
        "limit": limit,
    })


def _iso_to_timestamp(iso_str: str | None) -> float | None:
    """把 Atom ``published`` 时间戳解析为 UTC epoch，否则 None。"""
    if not iso_str:
        return None
    try:
        normalized = iso_str[:-1] + "+00:00" if iso_str.endswith("Z") else iso_str
        return datetime.fromisoformat(normalized).timestamp()
    except (ValueError, TypeError):
        return None


def _strip_html(content: str) -> str:
    """把 Reddit 嵌在 Atom 条目里的 HTML 正文裁成纯文本。"""
    if not content:
        return ""
    # Reddit 把真正的 selftext 包在 SC_OFF / SC_ON 标记之间。
    if "<!-- SC_OFF -->" in content and "<!-- SC_ON -->" in content:
        content = content.split("<!-- SC_OFF -->")[1].split("<!-- SC_ON -->")[0]
    text = re.sub(r"<[^>]+>", " ", content)
    return " ".join(html.unescape(text).split())


# Reddit 不给 Retry-After 时无头部 429 的退避时长。针对
# /r/{sub}/search.rss 实测过：间隔 8s、10s、30s 重试仍 429，
# 60s 才成功，所以更短的等待会把唯一一次重试花在注定失败的请求上（#1295）。
# 加入抖动，避免多个共享 IP 的分析同时重试、再次在限流上相撞。
_RETRY_FALLBACK_SECONDS = 60.0


def _jitter(seconds: float, frac: float = 0.2) -> float:
    """返回带 +/-``frac`` 随机抖动的 ``seconds``，让并发的运行
    在同一个按 IP 的限流下错开节奏。"""
    return seconds * (1.0 + random.uniform(-frac, frac))


def _retry_after_seconds(exc: HTTPError) -> float | None:
    """从 429 的 ``Retry-After`` 头部取得等待秒数，上限 60s。

    上限与 ``_RETRY_FALLBACK_SECONDS`` 一致：遵从比我们自己默认等待更短的
    时间，只会把唯一一次重试花在已知过早的请求上。

    仅当头部缺失或无法解析时返回 ``None``；合法的 ``Retry-After: 0``
    返回 ``0.0``（立即重试），而不是 ``None``。
    """
    try:
        val = exc.headers.get("Retry-After") if getattr(exc, "headers", None) else None
        return min(float(val), 60.0) if val is not None else None
    except (ValueError, TypeError, AttributeError):
        return None


# Reddit 搜索结果很小（一页）；限制读取量，以免被攻破或行为异常的端点
# 在解析前把无界正文流进内存。超量会抛 http.client.HTTPException，
# 两条抓取路径都已把它当作抓取失败（降级为空 / RSS）。
_MAX_FEED_BYTES = 5 * 1024 * 1024


def _read_capped(resp) -> bytes:
    """读取响应正文，上限 ``_MAX_FEED_BYTES``，超量则招异常。"""
    data = resp.read(_MAX_FEED_BYTES + 1)
    if len(data) > _MAX_FEED_BYTES:
        raise http.client.HTTPException(
            f"Reddit feed exceeded {_MAX_FEED_BYTES} bytes; refusing to parse"
        )
    return data


def _fetch_subreddit_rss(
    ticker: str,
    sub: str,
    limit: int,
    timeout: float,
    _retry: bool = True,
) -> list[dict] | None:
    """默认路径：解析某个 subreddit 的公开 Atom 搜索信息源。

    ``sub`` 可以是一个 subreddit，也可以是多个用 ``+`` 连接。遇到 429
    （Reddit 按 IP 的限流）时退避一次——有 ``Retry-After`` 则遵循——
    再放弃，以免一次突发就让信息源变空。

    搜索跑过了但什么都没匹配到时返回 ``[]``；抓取本身失败时返回 ``None``。
    调用方必须区分二者：把失败抓取渲染为“没有找到帖子”，等于给情绪分析师
    一个从未观测到的“无人讨论”（#1295）。
    """
    url = _RSS.format(sub=sub, qs=_search_qs(ticker, limit))
    req = Request(url, headers={"User-Agent": _UA})
    try:
        with urlopen(req, timeout=timeout) as resp:
            root = ET.fromstring(_read_capped(resp))
    except HTTPError as exc:
        if exc.code == 429 and _retry:
            # 严格遵循服务器给的 Retry-After（包括 0）；只对我们自己的兜底值
            # 加抖动，避免并发运行同步重试。
            retry_after = _retry_after_seconds(exc)
            wait = retry_after if retry_after is not None else _jitter(_RETRY_FALLBACK_SECONDS)
            logger.warning(
                "Reddit RSS 429 for r/%s · %s — backing off %.1fs then retrying once",
                sub, ticker, wait,
            )
            time.sleep(wait)
            return _fetch_subreddit_rss(ticker, sub, limit, timeout, _retry=False)
        logger.warning("Reddit RSS fetch failed for r/%s · %s: %s", sub, ticker, exc)
        return None
    except (OSError, http.client.HTTPException, ET.ParseError) as exc:
        # OSError 覆盖 URLError/TimeoutError/连接重置；HTTPException
        # 覆盖分块传输错误（IncompleteRead/BadStatusLine，#1024）。
        logger.warning("Reddit RSS fetch failed for r/%s · %s: %s", sub, ticker, exc)
        return None

    posts = []
    for entry in root.findall("atom:entry", _ATOM_NS)[:limit]:
        title_el = entry.find("atom:title", _ATOM_NS)
        published_el = entry.find("atom:published", _ATOM_NS)
        content_el = entry.find("atom:content", _ATOM_NS)
        category_el = entry.find("atom:category", _ATOM_NS)
        posts.append({
            "title": (title_el.text if title_el is not None else "") or "",
            "created_utc": _iso_to_timestamp(
                published_el.text if published_el is not None else None
            ),
            "selftext": _strip_html(content_el.text if content_el is not None else ""),
            # 合并信息源会给每个条目标注所属 subreddit；单 subreddit 信息源
            # 可能省略，那就只能是这一个。
            "subreddit": category_el.get("term") if category_el is not None
            else (sub if "+" not in sub else ""),
        })
    return posts


def fetch_reddit_posts(
    ticker: str,
    subreddits: Iterable[str] | None = None,
    *,
    limit_per_sub: int = 5,
    timeout: float = 10.0,
    start_date: str | None = None,
    end_date: str | None = None,
    screen=None,
) -> str:
    """抓取各财经 subreddit 中提及 ``ticker`` 的近期帖子（默认
    ``subreddits_for(ticker)``），返回格式化纯文本块。

    所有 subreddit 在一次合并信息源（``r/a+b+c``）中搜索：匿名 RSS
    约每 IP 每分钟只允许一个请求，所以每个 subreddit 发一次请求几乎每次
    运行都要退避。每个条目自带 subreddit 名，帖子再按它归组回去。

    给定 ``start_date``/``end_date``（yyyy-mm-dd）时，帖子会被裁剪到
    该窗口，使历史运行不会把当前讨论泄漏进回测（#1220）。

    给定 ``screen`` 时，它接收每帖标题和正文，返回逐帖的保留标记
    和置于块首的备注行。它在按 subreddit 截断之前运行，
    因此它保留的帖子能占满名额。
    """
    subreddits = list(subreddits or subreddits_for(ticker))
    # 加密货币以 Yahoo 对（BTC-USD）形式传入；用基础币种（"BTC"）搜索 Reddit，
    # 让查询真正命中讨论而不是几乎什么都搜不到。
    ticker = crypto_base(ticker) or ticker
    label = ", ".join(f"r/{s}" for s in subreddits)
    fetched = _fetch_subreddit_rss(ticker, "+".join(subreddits), _FEED_PAGE, timeout)
    if fetched is None:
        return f"<Reddit unavailable: fetch failed ({label}); this is not an absence of discussion>"

    window = bool(start_date and end_date)
    posts = _within_window(fetched, start_date, end_date)
    if not posts:
        gap = window and coverage_gap(
            _coverage_dates(fetched), start_date, end_date,
            "Reddit search", f"discussion of {ticker.upper()}",
        )
        period = f"within {start_date}..{end_date}" if window else "in the past 7 days"
        return gap or f"<no Reddit posts found mentioning {ticker.upper()} across {label} {period}>"

    def sub_of(p):
        return p.get("subreddit") or (subreddits[0] if len(subreddits) == 1 else "unknown")

    note, screened_out = "", set()
    if screen:
        keep, note = screen([f"{p.get('title') or ''}\n{p.get('selftext') or ''}"[:_SCREEN_CHARS]
                             for p in posts])
        screened_out = {sub_of(p).lower() for p, kept in zip(posts, keep, strict=True) if not kept}
        posts = [p for p, kept in zip(posts, keep, strict=True) if kept]

    # 按每个条目标注的 subreddit 归组，保持请求顺序。什么都不丢弃：
    # 单 subreddit 请求里未标注的帖子就属于它，其他名字自成一个块。
    by_sub = {s.lower(): (s, []) for s in subreddits}
    for p in posts:
        by_sub.setdefault(sub_of(p).lower(), (sub_of(p), []))[1].append(p)

    page_full = len(fetched) >= _FEED_PAGE
    blocks = []
    for sub, sub_posts in by_sub.values():
        if not sub_posts:
            if sub.lower() in screened_out:
                blocks.append(f"r/{sub}: <no posts about {ticker.upper()} after screening>")
            else:
                blocks.append(
                    f"r/{sub}: <not among the newest {_FEED_PAGE} matches across {label}>"
                    if page_full else f"r/{sub}: <no posts found mentioning {ticker.upper()}>"
                )
            continue
        sub_posts = sub_posts[:limit_per_sub]  # 信息源按最新在前
        lines = [f"r/{sub} — {len(sub_posts)} recent posts mentioning {ticker.upper()}:"]
        for p in sub_posts:
            title = (p.get("title") or "").replace("\n", " ").strip()
            created = p.get("created_utc")
            created_str = time.strftime("%Y-%m-%d", time.gmtime(created)) if created else "?"
            selftext = (p.get("selftext") or "").replace("\n", " ").strip()
            if len(selftext) > 240:
                selftext = selftext[:240] + "…"
            lines.append(
                f"  [{created_str}] {title}"
                + (f"\n    body excerpt: {selftext}" if selftext else "")
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(([note] if note else []) + blocks)
