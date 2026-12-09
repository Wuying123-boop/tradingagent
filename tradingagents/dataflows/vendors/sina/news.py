"""新浪财经个股新闻，服务 A 股与港股代码。

新浪的个股资讯页面列出带日期的标题（每页 40 条，最新的在前），用
``Page=N`` 向后翻页。无需 key 或登录即可覆盖新闻分析师的窗口。美股代码
有各自的新浪页面但列表为空，因此该供应商对美股报告自己未配置，
由路由降级到 Yahoo / Alpha Vantage。

北京时间壁钟与北京本地窗口比较：一次日期为今天的 A 股运行必须包含隔夜
和盘前标题，而 UTC 窗口会在北京时间 08:00 处把它们切掉。该信息源只提供
已发布的条目，且结束日期已被钳制到交易日，因此不引入任何未来信息。

该信息源只提供近期条目：当翻页到达不了窗口起点时，答案是一个
``coverage_gap`` 占位符，绝不声称该标的没有新闻。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from html import unescape

import pytz
import requests

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import coverage_gap, in_window
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)
from tradingagents.dataflows.symbols import normalize_symbol

logger = logging.getLogger(__name__)

PAGE_URL = "https://vip.stock.finance.sina.com.cn/corp/view/vCB_AllNewsStock.php"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_BEIJING = pytz.timezone("Asia/Shanghai")
_MAX_PAGES = 4          # 每页 40 条；对活跃 A 股约覆盖一周
_ITEM = re.compile(
    r"(\d{4}-\d{2}-\d{2})&nbsp;(\d{2}:\d{2})(?:&nbsp;|\s)*"
    r"<a[^>]+href=['\"]([^'\"]+)['\"][^>]*>(.*?)</a>",
    re.S,
)
_TAG = re.compile(r"<[^>]+>")


def _sina_symbol(canonical: str) -> str:
    listing = cn_listing(canonical)
    if listing is None:
        raise VendorNotConfiguredError(
            f"Sina Finance serves A-share and Hong Kong news, not {canonical!r}"
        )
    exchange, code = listing
    return f"{exchange}{code}"


def _page_html(sina_symbol: str, page: int) -> str:
    try:
        response = requests.get(
            PAGE_URL,
            params={"symbol": sina_symbol, "Page": page},
            headers={"User-Agent": USER_AGENT, "Referer": "https://finance.sina.com.cn/"},
            timeout=10,
            # 新浪从国内应答；走代理会拖慢调用甚至被重置，所以请求强制直连。
            # 境外兜底源保留各自的客户端，仍可使用代理。
            proxies={"http": None, "https": None},
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise VendorUnavailableError(
            f"Sina Finance request failed: {type(exc).__name__}"
        ) from exc
    return response.content.decode("gbk", errors="replace")


def _parse_page(html: str) -> list[dict]:
    """某一页上带日期的标题，最新的在前。"""
    marker = 'class="datelist"'
    start = html.find(marker)
    if start < 0:
        return []
    end = html.find("</ul>", start)
    block = html[start:end if end > start else start + 60000]
    items = []
    for date, clock, link, title in _ITEM.findall(block):
        title = re.sub(r"\s+", " ", unescape(_TAG.sub("", title))).strip()
        if not title:
            continue
        published = _BEIJING.localize(
            datetime.strptime(f"{date} {clock}", "%Y-%m-%d %H:%M")
        )
        items.append({
            "title": title,
            "link": unescape(link).strip(),
            "pub_date": published,
        })
    return items


def _format_items(ticker: str, items: list[dict]) -> str:
    body = []
    for item in items:
        body.append(f"### {item['title']} (source: 新浪财经)")
        body.append(f"Published: {item['pub_date'].strftime('%Y-%m-%d %H:%M')}")
        if item["link"]:
            body.append(f"Link: {item['link']}")
        body.append("")
    return "\n".join(body)


def get_news(ticker: str, start_date: str, end_date: str) -> str:
    """窗口内关于 ``ticker`` 的带日期中文标题。"""
    canonical = normalize_symbol(ticker)
    sina_symbol = _sina_symbol(canonical)
    limit = int(get_config()["news_article_limit"])

    start_dt = _BEIJING.localize(datetime.strptime(start_date, "%Y-%m-%d"))
    end_dt = _BEIJING.localize(datetime.strptime(end_date, "%Y-%m-%d"))

    collected: list[dict] = []
    seen_links: set[str] = set()
    dates: list[datetime] = []
    oldest = None
    first_page = ""

    for page in range(1, _MAX_PAGES + 1):
        page_html = _page_html(sina_symbol, page)
        if page == 1:
            first_page = page_html
        items = _parse_page(page_html)
        if not items:
            if page == 1:
                if "个股资讯" not in first_page:
                    raise VendorUnavailableError(
                        "Sina Finance answered with an unexpected page"
                    )
                raise NoMarketDataError(
                    ticker, canonical, "Sina Finance lists no articles for this symbol"
                )
            break
        for item in items:
            dates.append(item["pub_date"])
            oldest = item["pub_date"] if oldest is None else min(oldest, item["pub_date"])
            if not in_window(item["pub_date"], start_dt, end_dt):
                continue
            key = item["link"] or item["title"]
            if key in seen_links:
                continue
            seen_links.add(key)
            collected.append(item)
            if len(collected) >= limit:
                break
        if len(collected) >= limit:
            break
        if oldest is not None and oldest < start_dt - timedelta(days=1):
            break

    if collected:
        body = _format_items(ticker, collected[:limit])
        return f"## {ticker} News, from {start_date} to {end_date}:\n\n{body}"

    gap = coverage_gap(dates, start_date, end_date, "Sina Finance news", f"news for {ticker}")
    return gap or f"No news found for {ticker} between {start_date} and {end_date}"
