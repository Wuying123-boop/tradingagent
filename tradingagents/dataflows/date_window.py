"""所有带日期的路径共用的点时间规则：数据只截止到运行当天。

- ``as_of`` / ``as_of_window`` 把模型请求的日期或窗口钳制到交易日期，
  使任何工具都不会带着更晚的日期去访问供应商；并且始终以 ``YYYY-MM-DD``
  交出：供应商按文本比较日期。
- ``in_window`` 把带日期的条目（新闻、StockTwits、Reddit）裁到分析窗口：
  时间戳归一化为 UTC，上界为 ``end`` 之后那天零点且不含，
  且只有窗口延伸到当前时才保留无日期条目，因为回测无法证明它不是来自未来
  （#1126, #1220）。
- ``coverage_gap`` 把某信息源无法覆盖的窗口报告为不可用，而不是空。
- ``withhold_live_profile`` 在历史运行中不提供当日快照。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta


def to_utc(dt: datetime) -> datetime:
    """把 datetime 归一化为带 UTC 时区；无时区的值按 UTC 处理。"""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def in_window(pub_dt: datetime | None, start_dt: datetime, end_dt: datetime) -> bool:
    """某个条目是否属于半开窗口 ``[start, end + 1 天)``。

    ``pub_dt`` 为 None 表示无日期：仅当窗口延伸到当前时才保留。
    """
    end = to_utc(end_dt)
    if pub_dt is not None:
        return to_utc(start_dt) <= to_utc(pub_dt) < end + timedelta(days=1)
    return end >= datetime.now(UTC) - timedelta(days=1)


def get_current_date() -> str:
    """今天的日期，YYYY-MM-DD。"""
    return date.today().strftime("%Y-%m-%d")


def is_historical(run_date) -> bool:
    """本次运行是否早于今天，从而仅实时可得的数据会来自它之后。"""
    return bool(run_date) and str(run_date) < get_current_date()


def coverage_gap(
    dates, start_date: str, end_date: str, source: str, subject: str
) -> str | None:
    """某个信息源未能完整观测到窗口时的占位文本，否则 None。

    Yahoo 新闻以及 Reddit、StockTwits 信息源无论请求什么窗口都返回最新的几条，
    所以对一个它们从未观测过的窗口说“没找到”，等于宣称一个无人见过的不存在。
    当覆盖范围够到窗口第一天且窗口在今天结束，才算观测过；
    此时空结果才是真的不存在，函数返回 None。

    ``dates`` 是返回条目的时间戳，对固定回溯期信息源还包括回溯起点。
    最旧的那个只在信息源按最新优先返回且时间上连续时才界定覆盖范围；
    合并或按相关度排序的结果不传 dates，只以当前时间为界。
    """
    now = datetime.now(UTC)
    oldest = min((to_utc(d) for d in dates if d is not None), default=now)
    if datetime.strptime(end_date, "%Y-%m-%d").date() > now.date():
        reason = "the window extends past today"
    elif oldest.date() > datetime.strptime(start_date, "%Y-%m-%d").date():
        reason = "it only serves recent items"
    else:
        return None
    return f"<{source} unavailable for {start_date}..{end_date}: {reason}, so this is not an absence of {subject}>"


def _parse(date: str | None) -> datetime | None:
    try:
        return datetime.strptime(date, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def as_of(requested: str | None, trade_date: str) -> str | None:
    """工具实际服务的日期：模型给的日期，但绝不晚于运行当天。

    模型可能漏掉日期，或传今天而不是分析日，这会绕过工具背后所有点时间防护。
    日期以其规范形式服务："2026-7-3" 按文本比较会晚于 "2026-07-23"。
    ``trade_date`` 为空（在 graph 运行之外直接调用）时原样透传请求。
    """
    parsed = _parse(requested)
    if not trade_date:
        return requested if parsed is None else f"{parsed:%Y-%m-%d}"
    return f"{parsed:%Y-%m-%d}" if parsed is not None and parsed <= _parse(trade_date) else trade_date


def as_of_window(start_date: str, end_date: str, trade_date: str) -> tuple[str, str]:
    """``[start, end]``，其中 end 被钳制到运行日期。

    完全晚于运行日期的窗口保持长度不变，整体向前移到在那里结束。
    无法解析的 end 视为运行日期；但无法解析的 start 或 start 晚于 end 的情形
    无法推断任何窗口，因此抛出 ValueError 交由调用方回传（#1476）。
    """
    start, old_end = _parse(start_date), _parse(end_date)
    if start is None:
        raise ValueError(f"start_date {start_date!r} is not a date; give it as YYYY-MM-DD")
    if old_end is not None and start > old_end:
        raise ValueError(f"start_date {start_date} is after end_date {end_date}; give the earlier date first")
    end = as_of(end_date, trade_date)
    end_dt = _parse(end)
    if end_dt is None or end_dt == old_end or start <= end_dt:
        return f"{start:%Y-%m-%d}", end
    span = (old_end - start) if old_end is not None and old_end >= start else timedelta(0)
    return f"{end_dt - span:%Y-%m-%d}", end


def withhold_live_profile(as_of_date: str | None, label: str) -> str | None:
    """代替仅实时可得的公司概况而给出的说明，或 None 表示正常提供。

    供应商的“公司概况”端点（yfinance ``Ticker.info``、Alpha Vantage
    ``OVERVIEW``）不携带历史版本——连名称、板块和行业都没有，
    而这些会随公司改名或重新分类而变化——所以把它提供给一次日期在过去的
    运行，就会泄露决策之后的信息（#1300）。所有基本面供应商都按这条规则
    不提供，因此在它们之间切换不会重新引入泄漏。
    """
    if not is_historical(as_of_date):
        return None
    return (
        f"# Company Fundamentals for {label}\n"
        f"# Point-in-time as of: {as_of_date}\n\n"
        f"Profile fundamentals are withheld for this date. This vendor serves "
        f"only present-day values with no historical vintage: market "
        f"cap, valuation multiples, the 52-week range and TTM income move with "
        f"today's quote, and even the name, sector and industry reflect today "
        f"rather than {as_of_date} (companies rename and get reclassified). "
        f"Serving them would put post-decision information into a {as_of_date} "
        f"analysis. Statements filed by {as_of_date} are served as filed where "
        f"the filing date is known (SEC EDGAR, for US filers)."
    )


def withhold_undisclosed_trades(as_of_date: str | None, label: str) -> str | None:
    """代替无申报日期的内部人交易而给出的说明，或 None 表示正常提供。

    按交易发生时间标注内部人交易的供应商（Yahoo、Alpha Vantage）无法说明
    它何时公开：其 Form 4 最多晚两个工作日才申报。对过去的运行会这样告知，
    而不是提供可能尚未披露的交易。
    """
    if not is_historical(as_of_date):
        return None
    return (
        f"# Insider Transactions for {label}\n"
        f"# Point-in-time as of: {as_of_date}\n\n"
        f"Insider transactions are withheld for this date. This vendor dates a trade "
        f"by when it happened and reports no filing date, so it cannot show which "
        f"trades were public on {as_of_date}."
    )


def withhold_undated_statements(as_of_date: str | None, label: str, title: str) -> str | None:
    """代替无申报日期的报表而给出的说明，或 None 表示正常提供。

    按报表所属期间标注日期的供应商（Yahoo、Alpha Vantage）无法说明其数字
    何时公开：公司会在期间结束后数周才申报，因此一次日期落在这个间隔里的运行
    会读到当时尚不可知的数字。对过去的运行会这样告知；
    而 SEC EDGAR 标注每份申报的日期，因此对美国申报人按申报时点提供。
    """
    if not is_historical(as_of_date):
        return None
    return (
        f"# {title} for {label}\n"
        f"# Point-in-time as of: {as_of_date}\n\n"
        f"{title} data is withheld for this date. This vendor dates a statement by "
        f"the period it covers and reports no filing date, so it cannot show which "
        f"figures were public on {as_of_date}. SEC EDGAR serves US filers as filed."
    )
