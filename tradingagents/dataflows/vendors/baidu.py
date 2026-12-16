"""百度股市通的财报日历（预约披露/发布日）。

财报日期是事件风险：持仓在财报公布前后波动最大。AKShare 封装了百度的
``stock_calendar_report_baidu``，但一次只查询一天；这里直接调用同一个公开
日历接口，按日期范围取回一次运行关心的窗口，并只保留标的自己的记录。

对 A 股、港股和美股都返回公司自己公布的日期与发布时段（盘前/盘后）。
历史运行只保留分析日当天或之前的日历条目：接口返回的是*当前*的日历快照，
分析日之后才公告或改期的日期不是当时可知的信息。
"""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import requests

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import get_current_date, is_historical
from tradingagents.dataflows.errors import NoMarketDataError, VendorUnavailableError
from tradingagents.dataflows.files import replace_file

logger = logging.getLogger(__name__)

_CALENDAR_URL = "https://finance.pae.baidu.com/sapi/v1/financecalendar"
_HEADERS = {
    "accept": "application/vnd.finance-web.v1+json",
    "origin": "https://finance.baidu.com",
    "referer": "https://finance.baidu.com/",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
    ),
}

_PAGE_SIZE = 100
_MAX_RANGE_DAYS = 31       # 接口按自然月左右分段时最稳
_MAX_PAGES = 80            # 单次窗口的行数上限，避免失控抓取
_MAX_WORKERS = 4
_CACHE_TTL_SECONDS = 12 * 60 * 60

_US_TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]*$")
_MARKET_LABELS = {"ab": "A-share", "hk": "HK", "us": "US"}


def _identity(ticker: str) -> tuple[str, str] | None:
    """返回 ``(百度代码, 市场)``；标的没有股票财报日历时返回 None。"""
    title = (ticker or "").strip().upper()
    listing = cn_listing(title)
    if listing is not None:
        exchange, code = listing
        return code, "ab" if exchange in ("sh", "sz") else "hk"
    if _US_TICKER.match(title) and not title.startswith("^"):
        return title, "us"
    return None


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _fetch_page(start: str, end: str, market: str, page: int) -> tuple[list[dict], int]:
    """日历的一页，以及该窗口（按市场过滤后）的总行数。"""
    try:
        response = requests.get(
            _CALENDAR_URL,
            params={
                "start_date": start,
                "end_date": end,
                "pn": str(page),
                "rn": str(_PAGE_SIZE),
                "cate": "report_time",
                "finClientType": "pc",
                "market": market,
            },
            headers=_HEADERS,
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise VendorUnavailableError(
            f"Baidu earnings calendar request failed ({type(exc).__name__})"
        ) from exc
    except ValueError as exc:
        raise VendorUnavailableError(
            "Baidu earnings calendar returned an unreadable response"
        ) from exc

    if payload.get("ResultCode") not in (0, "0", None):
        raise VendorUnavailableError(
            f"Baidu earnings calendar returned ResultCode {payload.get('ResultCode')}"
        )
    days = (payload.get("Result") or {}).get("calendarInfo") or []
    rows = [
        row
        for day in days
        for row in (day.get("list") or [])
        if str(row.get("market", "")).lower() == market
    ]
    return rows, sum(_int(day.get("total")) for day in days)


def _fetch_range(start: str, end: str, market: str) -> tuple[list[dict], bool]:
    """一个窗口内的全部记录；第二个值表示是否完整取回（未触及页数上限）。"""
    first_page, total = _fetch_page(start, end, market, 0)
    rows = list(first_page)
    pages = min((total + _PAGE_SIZE - 1) // _PAGE_SIZE, _MAX_PAGES)
    if pages > 1:
        with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as pool:
            rest = pool.map(lambda page: _fetch_page(start, end, market, page), range(1, pages))
            for part, _ in rest:
                rows.extend(part)
    return rows, total <= pages * _PAGE_SIZE


def _cached_range(start: str, end: str, market: str) -> list[dict]:
    name = f"calendar_{market}_{start}_{end}.json"
    path = Path(get_config()["data_cache_dir"]) / "baidu_calendar" / name
    if path.exists() and time.time() - path.stat().st_mtime < _CACHE_TTL_SECONDS:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass  # 截断的文件算未命中
    rows, complete = _fetch_range(start, end, market)
    if complete:
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_file(
            path,
            lambda temp: Path(temp).write_text(json.dumps(rows), encoding="utf-8"),
        )
    return rows


def _chunks(start: date, end: date):
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=_MAX_RANGE_DAYS - 1), end)
        yield cursor.isoformat(), chunk_end.isoformat()
        cursor = chunk_end + timedelta(days=1)


def _bounded(value: int | None, default: int, maximum: int) -> int:
    try:
        number = int(value) if value is not None else default
    except (TypeError, ValueError):
        number = default
    return max(0, min(number, maximum))


def _markdown_table(rows: list[dict]) -> str:
    lines = [
        "| Date | Event | Exchange | Time |",
        "| --- | --- | --- | --- |",
    ]
    for row in rows:
        event = str(row.get("reportType") or "").replace("|", "\\|")
        time_text = str(row.get("time") or "").strip()
        lines.append(
            "| "
            + " | ".join([
                str(row.get("date") or ""),
                event,
                str(row.get("exchange") or ""),
                "" if time_text == "--" else time_text,
            ])
            + " |"
        )
    return "\n".join(lines)


def get_earnings_calendar(
    ticker: str,
    as_of_date: str | None = None,
    look_back_days: int | None = 30,
    look_ahead_days: int | None = 60,
) -> str:
    """截至 ``as_of_date`` 可确认的财报日期（近期已公布与即将公布）。

    历史运行只返回日期不晚于分析日的条目；分析日之后才公告或改期的日期
    属于当前快照才有的信息，不会提供给过去日期的分析。
    """
    identity = _identity(ticker)
    if identity is None:
        raise NoMarketDataError(ticker, ticker, "no earnings calendar for this instrument")
    code, market = identity

    as_of = as_of_date or get_current_date()
    try:
        as_of_day = date.fromisoformat(as_of)
    except ValueError as exc:
        raise ValueError(f"as_of_date {as_of!r} is not YYYY-MM-DD") from exc

    back = _bounded(look_back_days, 30, 180)
    ahead = _bounded(look_ahead_days, 60, 120)
    start = as_of_day - timedelta(days=back)
    withheld = is_historical(as_of)
    end = as_of_day if withheld else as_of_day + timedelta(days=ahead)

    rows: list[dict] = []
    for chunk_start, chunk_end in _chunks(start, end):
        rows.extend(_cached_range(chunk_start, chunk_end, market))

    wanted = code.upper()
    matches = [
        row for row in rows
        if str(row.get("code", "")).upper() == wanted
        and start.isoformat() <= str(row.get("date") or "") <= end.isoformat()
    ]
    seen: set[tuple] = set()
    unique: list[dict] = []
    for row in matches:
        key = (row.get("date"), row.get("reportType"), row.get("time"), row.get("exchange"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    unique.sort(key=lambda row: (str(row.get("date") or ""), str(row.get("time") or "")))

    header = [
        f"# Earnings Calendar for {ticker.upper()} ({code}, {_MARKET_LABELS[market]})",
        f"# Source: Baidu Finance calendar (百度股市通), retrieved {get_current_date()}",
        f"# Window: {start.isoformat()} .. {end.isoformat()}",
    ]
    if withheld:
        header.append(
            f"# Point-in-time as of {as_of}: dates after the analysis date are withheld"
        )
    header.append("")

    if not unique:
        header.append(
            f"No earnings events for {ticker.upper()} were listed between "
            f"{start.isoformat()} and {end.isoformat()}."
        )
        if withheld:
            header.append(
                "The current calendar's later dates are not point-in-time for this "
                "analysis date and were not used."
            )
        else:
            header.append(
                "This means the calendar lists no confirmed or scheduled report in "
                "this window, not that the company will not report."
            )
        return "\n".join(header) + "\n"

    header.append(_markdown_table(unique))
    header.append("")
    if withheld:
        header.append(
            "Only events dated on or before the analysis date are shown; the "
            "calendar is a current snapshot, so later rescheduling was not used."
        )
    else:
        header.append(
            "Dates and session times are as published by the calendar; confirm "
            "with the company's announcement before relying on the exact timing."
        )
    return "\n".join(header) + "\n"
