"""东方财富-财报预约披露日历（A 股）。

每家公司每个报告期都有一条预约披露记录：首次预约日、最多三次改期、
以及实际披露日。东财的数据中心接口支持按证券代码一次取回全部历史，
所以这里不需要像 ``stock_yysj_em`` 那样按报告期分页拉全市场。

历史运行只使用实际披露日在分析日当天或之前的记录：预约日期会改期，
而改期公告的时间不在数据里，无法证明它在分析日时已经公开。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.date_window import get_current_date, is_historical
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)

from .common import get_json

_APPOINTMENT_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_REFERER = "https://data.eastmoney.com/"
_CHANGE_FIELDS = ("FIRST_CHANGE_DATE", "SECOND_CHANGE_DATE", "THIRD_CHANGE_DATE")


def _date(value) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _period(report_date: date) -> str:
    label = {3: "Q1", 6: "Q2", 9: "Q3", 12: "annual"}.get(report_date.month)
    return f"{report_date.year} {label}" if label else report_date.isoformat()


def _bounded(value: int | None, default: int, maximum: int) -> int:
    try:
        number = int(value) if value is not None else default
    except (TypeError, ValueError):
        number = default
    return max(0, min(number, maximum))


def _rows(ticker: str) -> tuple[str, list[dict]]:
    listing = cn_listing(ticker)
    if listing is None or listing[0] not in ("sh", "sz"):
        raise VendorNotConfiguredError(
            f"Eastmoney earnings calendar covers A-share filings only, not {ticker!r}"
        )
    code = listing[1]
    payload = get_json(
        _APPOINTMENT_URL,
        params={
            "reportName": "RPT_PUBLIC_BS_APPOIN",
            "columns": "ALL",
            "pageSize": "100",
            "pageNumber": "1",
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
            "filter": f'(SECURITY_CODE="{code}")',
            "source": "WEB",
            "client": "WEB",
        },
        referer=_REFERER,
    )
    if not payload.get("success"):
        raise VendorUnavailableError(
            f"Eastmoney earnings calendar refused the query: {payload.get('message')}"
        )
    rows = (payload.get("result") or {}).get("data") or []
    return code, rows


def get_earnings_calendar(
    ticker: str,
    as_of_date: str | None = None,
    look_back_days: int | None = 30,
    look_ahead_days: int | None = 60,
) -> str:
    """A 股的近期已披露与即将披露财报日期。"""
    code, rows = _rows(ticker)
    if not rows:
        raise NoMarketDataError(ticker, code, "no earnings appointment rows")

    as_of = as_of_date or get_current_date()
    try:
        as_of_day = date.fromisoformat(as_of)
    except ValueError as exc:
        raise ValueError(f"as_of_date {as_of!r} is not YYYY-MM-DD") from exc

    back = _bounded(look_back_days, 30, 180)
    ahead = _bounded(look_ahead_days, 60, 180)
    start = as_of_day - timedelta(days=back)
    withheld = is_historical(as_of)
    end = as_of_day if withheld else as_of_day + timedelta(days=ahead)

    events: list[dict] = []
    for row in rows:
        report_date = _date(row.get("REPORT_DATE"))
        actual = _date(row.get("ACTUAL_PUBLISH_DATE"))
        first = _date(row.get("FIRST_APPOINT_DATE"))
        changes = [d for d in (_date(row.get(field)) for field in _CHANGE_FIELDS) if d]
        if report_date is None:
            continue
        if actual is not None and start <= actual <= end:
            events.append({
                "date": actual,
                "status": "reported",
                "period": _period(report_date),
            })
            continue
        # 历史运行：没有实际披露日的记录不提供——改期公告的时间无法从数据里确认。
        if withheld:
            continue
        schedule = max([first, *changes]) if first or changes else None
        if schedule is not None and as_of_day < schedule <= end:
            events.append({
                "date": schedule,
                "status": "scheduled",
                "period": _period(report_date),
            })

    seen: set[tuple] = set()
    unique: list[dict] = []
    for event in events:
        key = (event["date"], event["period"], event["status"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(event)
    unique.sort(key=lambda event: event["date"])

    header = [
        f"# Earnings Calendar for {ticker.upper()} ({code}, A-share)",
        f"# Source: Eastmoney 预约披露, retrieved {get_current_date()}",
        f"# Window: {start.isoformat()} .. {end.isoformat()}",
    ]
    if withheld:
        header.append(
            f"# Point-in-time as of {as_of}: only actual disclosures on or before "
            f"this date are shown"
        )
    header.append("")

    if not unique:
        header.append(
            f"No earnings events for {ticker.upper()} were listed between "
            f"{start.isoformat()} and {end.isoformat()}."
        )
        if withheld:
            header.append(
                "Scheduled dates after the analysis date are not point-in-time "
                "and were not used."
            )
        else:
            header.append(
                "This means the exchange appointment table lists no report in "
                "this window, not that the company will not report."
            )
        return "\n".join(header) + "\n"

    header.extend([
        "| Date | Status | Report period |",
        "| --- | --- | --- |",
    ])
    for event in unique:
        header.append(
            "| "
            + " | ".join([
                event["date"].isoformat(),
                event["status"],
                event["period"],
            ])
            + " |"
        )
    header.append("")
    if withheld:
        header.append(
            "Only reports actually published on or before the analysis date are "
            "shown; later rescheduling is not point-in-time."
        )
    else:
        header.append(
            "Scheduled dates use the latest appointment/change in the exchange "
            "table; confirm with the company's announcement."
        )
    return "\n".join(header) + "\n"
