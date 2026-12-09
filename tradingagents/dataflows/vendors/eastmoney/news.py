"""东财 7×24 快讯，作为国内的全球新闻源。

每条包含北京时间壁钟的 ``showtime``、标题和摘要，所以与其他新闻供应商一样
适用同一条点时间规则：只保留落在请求窗口内的条目，当该信息源回溯不到
窗口起点时，用 ``coverage_gap`` 如实说明，而不是声称没有新闻。

窗口本身是北京时间：一次日期为今天的运行必须能读到隔夜和盘前快讯，
而 UTC 窗口会在北京时间 08:00 处把它们切掉。该信息源只提供已发布的条目，
且结束日期被钳制到交易日，因此不引入任何未来信息。

该端点每次分页 100 条。当到达窗口起点、已收集到请求的文章数，
或达到分页上限（避免一次分析反复冲击站点）时停止翻页。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta

import pytz

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import coverage_gap, in_window
from tradingagents.dataflows.errors import VendorUnavailableError

from .common import get_text

logger = logging.getLogger(__name__)

PAGE_URL = "https://newsapi.eastmoney.com/kuaixun/v1/getlist_102_ajaxResult_100_{page}_.html"
_MAX_PAGES = 20
_AJAX = re.compile(r"var ajaxResult=(\{.*\})", re.S)
_BEIJING = pytz.timezone("Asia/Shanghai")


def _parse_showtime(value) -> datetime | None:
    """把东财的北京时间壁钟 ``YYYY-MM-DD HH:MM:SS`` 解析为带时区的时间。"""
    try:
        naive = datetime.strptime(str(value).strip(), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    return _BEIJING.localize(naive)


def _page_items(page: int) -> list[dict]:
    """一页快讯条目；返回结构变了就当作该供应商失败。"""
    text = get_text(PAGE_URL.format(page=page))
    match = _AJAX.search(text)
    if not match:
        raise VendorUnavailableError("Eastmoney fast news answered with an unexpected payload")
    try:
        payload = json.loads(match.group(1))
    except ValueError as exc:
        raise VendorUnavailableError("Eastmoney fast news answered with malformed JSON") from exc
    items = payload.get("LivesList") if isinstance(payload, dict) else None
    return list(items or [])


def _format_items(items: list[dict]) -> str:
    lines = []
    for item in items:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        lines.append(f"### {title} (source: 东方财富)")
        digest = str(item.get("digest") or "").strip()
        if digest:
            lines.append(digest)
        published = _parse_showtime(item.get("showtime"))
        if published is not None:
            lines.append(f"Published: {published.strftime('%Y-%m-%d %H:%M')}")
        url = str(item.get("url_w") or item.get("url_m") or "").strip()
        if url:
            lines.append(f"Link: {url}")
        lines.append("")
    return "\n".join(lines)


def get_global_news(
    as_of_date: str,
    look_back_days: int | None = None,
    limit: int | None = None,
) -> str:
    """请求窗口内的中文全球市场快讯。"""
    config = get_config()
    if look_back_days is None:
        look_back_days = config["global_news_lookback_days"]
    if limit is None:
        limit = config["global_news_article_limit"]

    # 交易所本地（北京）窗口：日期为今天的运行必须包含隔夜和盘前快讯，
    # 而 UTC 窗口会在 08:00 处把它们切掉。
    end_dt = _BEIJING.localize(datetime.strptime(as_of_date, "%Y-%m-%d"))
    start_dt = end_dt - timedelta(days=int(look_back_days))

    collected: list[dict] = []
    seen: set[str] = set()
    dates: list[datetime] = []
    oldest: datetime | None = None

    for page in range(1, _MAX_PAGES + 1):
        items = _page_items(page)
        if not items:
            break
        for item in items:
            published = _parse_showtime(item.get("showtime"))
            if published is not None:
                dates.append(published)
                oldest = published if oldest is None else min(oldest, published)
            if not in_window(published, start_dt, end_dt):
                continue
            title = str(item.get("title") or "").strip()
            if not title or title in seen:
                continue
            seen.add(title)
            collected.append(item)
            if len(collected) >= int(limit):
                break
        if len(collected) >= int(limit):
            break
        # 一旦某页已经到达窗口起点之前，后面的页只会更旧。
        if oldest is not None and oldest < start_dt:
            break

    body = _format_items(collected[: int(limit)])
    start_date = start_dt.strftime("%Y-%m-%d")
    if body:
        return f"## Global Market News, from {start_date} to {as_of_date}:\n\n{body}"

    gap = coverage_gap(dates, start_date, as_of_date, "Eastmoney fast news", "market news")
    return gap or f"No global news found between {start_date} and {as_of_date}"
