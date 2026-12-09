"""AKShare 个股新闻：东财的搜索信息源，服务 A 股、港股与美股代码。

新浪只列 A 股和港股标题，而 Yahoo 在国内网络不可达，所以美股 ticker 原本
没有国内新闻供应商。AKShare 的 ``stock_news_em`` 封装东财公开的新闻搜索，
它从与行情供应商相同的国内边缘节点应答三个市场。

该信息源只返回最新文章的一页且不向后翻页，所以到达不了的窗口会用
``coverage_gap`` 如实说明，而不是当作没有新闻。
"""

from __future__ import annotations

from datetime import datetime

import pytz

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import coverage_gap, in_window
from tradingagents.dataflows.errors import NoMarketDataError
from tradingagents.dataflows.symbols import normalize_symbol

from .common import call, import_akshare

_BEIJING = pytz.timezone("Asia/Shanghai")
_BODY_CHARS = 300


def _search_symbol(canonical: str) -> str:
    """东财新闻搜索接受的代码：6 位 A 股、5 位港股或 ticker。"""
    listing = cn_listing(canonical)
    if listing is not None:
        return listing[1]
    # 东财用点号写美股类别（BRK.B）；Yahoo 写作 BRK-B。
    return canonical.replace("-", ".")


def _published_at(value) -> datetime | None:
    """把北京时间壁钟的 ``发布时间`` 解析为带时区 datetime，否则 None。"""
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value or "").strip()
        moment = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                moment = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if moment is None:
            return None
    return _BEIJING.localize(moment) if moment.tzinfo is None else moment.astimezone(_BEIJING)


def get_news(ticker: str, start_date: str, end_date: str) -> str:
    """窗口内关于 ``ticker`` 的带日期东财标题。"""
    canonical = normalize_symbol(ticker)
    ak = import_akshare()
    frame = call("news", ak.stock_news_em, symbol=_search_symbol(canonical))
    if frame is None or frame.empty or "新闻标题" not in frame.columns:
        raise NoMarketDataError(ticker, canonical, "AKShare returned no news rows")

    limit = int(get_config()["news_article_limit"])
    start_dt = _BEIJING.localize(datetime.strptime(start_date, "%Y-%m-%d"))
    end_dt = _BEIJING.localize(datetime.strptime(end_date, "%Y-%m-%d"))

    seen_links: set[str] = set()
    dates: list[datetime] = []
    body: list[str] = []
    for _, row in frame.iterrows():
        published = _published_at(row.get("发布时间"))
        if published is not None:
            dates.append(published)
        if len(body) >= limit or not in_window(published, start_dt, end_dt):
            continue
        title = str(row.get("新闻标题") or "").strip()
        if not title:
            continue
        link = str(row.get("新闻链接") or "").strip()
        if link:
            if link in seen_links:
                continue
            seen_links.add(link)
        source = str(row.get("文章来源") or "").strip() or "东方财富"
        body.append(f"### {title} (source: {source})")
        digest = " ".join(str(row.get("新闻内容") or "").split())
        if digest:
            body.append(digest[:_BODY_CHARS])
        if published is not None:
            body.append(f"Published: {published.strftime('%Y-%m-%d %H:%M')}")
        if link:
            body.append(f"Link: {link}")
        body.append("")

    if body:
        resolved = "" if canonical == ticker.upper() else f" (resolved to {canonical})"
        return (
            f"## {ticker}{resolved} News, from {start_date} to {end_date}:\n\n"
            + "\n".join(body)
        )

    gap = coverage_gap(
        dates, start_date, end_date, "Eastmoney news search", f"news for {ticker}"
    )
    return gap or f"No news found for {ticker} between {start_date} and {end_date}"
