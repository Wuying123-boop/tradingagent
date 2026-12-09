"""基于 yfinance 的新闻数据获取函数。"""

import contextlib
from datetime import UTC, datetime

import yfinance as yf
from dateutil.relativedelta import relativedelta

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import coverage_gap, in_window
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.symbols import normalize_symbol
from tradingagents.dataflows.vendors.yahoo.common import yf_retry


def _extract_article_data(article: dict) -> dict:
    """从 yfinance 新闻格式中提取文章数据（兼容嵌套的 'content' 结构）。

    Yahoo 会把部分字段写成 null 而不是省略，所以字段在 null 与缺失 key
    两种情况下都回退到默认值（#1458）。
    """
    content = article.get("content")
    if isinstance(content, dict):
        url_obj = content.get("canonicalUrl") or content.get("clickThroughUrl") or {}
        pub_date_str = content.get("pubDate") or ""
        pub_date = None
        if pub_date_str:
            with contextlib.suppress(ValueError, AttributeError):
                pub_date = datetime.fromisoformat(pub_date_str.replace("Z", "+00:00"))

        return {
            "title": content.get("title") or "No title",
            "summary": content.get("summary") or "",
            "publisher": (content.get("provider") or {}).get("displayName") or "Unknown",
            "link": url_obj.get("url") or "",
            "pub_date": pub_date,
        }
    # 扁平结构的兜底。解析 epoch 发布时间，让扁平文章也能按日期过滤
    # （否则它们会绕过历史窗口并泄漏未来新闻，#992/#1007）。
    pub_date = None
    ts = article.get("providerPublishTime")
    if ts:
        # epoch 秒是 UTC；按 UTC 解析，使过滤不随宿主机时区漂移（#1126）。
        with contextlib.suppress(ValueError, OSError, TypeError):
            pub_date = datetime.fromtimestamp(ts, tz=UTC)
    return {
        "title": article.get("title") or "No title",
        "summary": article.get("summary") or "",
        "publisher": article.get("publisher") or "Unknown",
        "link": article.get("link") or "",
        "pub_date": pub_date,
    }


def _search_news(canonical: str, limit: int) -> tuple[list, bool]:
    """Yahoo 搜索中标记了 ``canonical`` 的文章，以及它是否认识该代码。

    行情信息源为空时搜索仍然应答，但它的文章是按相关性挑选的样本，
    有些标记是宽松的；只有带该代码标签的文章才真正关于它。
    """
    search = yf_retry(lambda: yf.Search(canonical, news_count=limit))
    if search is None:  # Yahoo 回答“未找到”：它的搜索服务不可用
        return [], False
    tagged = [
        a for a in (search.news or [])
        if canonical in (t.upper() for t in a.get("relatedTickers") or [])
    ]
    knows = any((q.get("symbol") or "").upper() == canonical for q in search.quotes or [])
    return tagged, knows or bool(search.news)


def _format_articles(articles: list[dict]) -> str:
    out = ""
    for data in articles:
        out += f"### {data['title']} (source: {data['publisher']})\n"
        if data["summary"]:
            out += f"{data['summary']}\n"
        if data["link"]:
            out += f"Link: {data['link']}\n"
        out += "\n"
    return out


def get_news_yfinance(
    ticker: str,
    start_date: str,
    end_date: str,
) -> str:
    """窗口内关于 ``ticker`` 的新闻，来自 Yahoo Finance。

    优先使用该代码的行情信息源。它为空时，Yahoo 搜索提供带该代码标签的
    文章；若它也没有，或两者都不应答，则 Yahoo 新闻不可用——这不是没有新闻，
    会尝试下一家已配置的供应商。搜索结果是样本，所以窗口内找不到
    绝不读作“没有新闻”。
    """
    article_limit = get_config()["news_article_limit"]
    # 与其他 yfinance 路径一致，用归一化后的代码查询 Yahoo——
    # 否则裸的经纪商/外汇/加密货币别名（XAUUSD、BTCUSD）会静默返回空新闻。
    # 报告标题里仍保留用户的原始 ticker。
    canonical = normalize_symbol(ticker)
    resolved = "" if canonical == ticker else f" (resolved to {canonical})"
    subject = f"news for {ticker}{resolved}"
    feed = yf_retry(lambda: yf.Ticker(canonical).get_news(count=article_limit)) or []
    articles = [_extract_article_data(a) for a in feed]
    if not feed:
        found, answered = _search_news(canonical, article_limit)
        if not answered:
            raise VendorUnavailableError(f"Yahoo Finance returned no news response for {canonical}")
        if not found:
            # 行情信息源为空时，没有带标签的文章并不说明公司的新闻状况
            # （多数非美股上市代码 Yahoo 不给任何文章打标签）。
            raise VendorUnavailableError(f"Yahoo Finance has no news articles tagged {canonical}")
        articles = [_extract_article_data(a) for a in found]

    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    # 只保留请求窗口内的文章（点时间安全）。
    in_range = [a for a in articles if in_window(a["pub_date"], start_dt, end_dt)]
    if in_range:
        return f"## {ticker}{resolved} News, from {start_date} to {end_date}:\n\n{_format_articles(in_range)}"

    if not feed:
        return (f"<Yahoo Finance news unavailable for {start_date}..{end_date}: Yahoo search "
                f"returns only a sample of recent articles about {canonical}, so this is not "
                f"an absence of {subject}>")
    gap = coverage_gap(
        (a["pub_date"] for a in articles),
        start_date, end_date, "Yahoo Finance news", subject,
    )
    return gap or f"No news found for {ticker}{resolved} between {start_date} and {end_date}"


def get_global_news_yfinance(
    as_of_date: str,
    look_back_days: int | None = None,
    limit: int | None = None,
) -> str:
    """
    使用 yfinance Search 获取全球/宏观财经新闻。

    Args:
        as_of_date: 当前日期，yyyy-mm-dd 格式
        look_back_days: 回溯天数。``None`` 时回退到当前配置的
            ``global_news_lookback_days``。
        limit: 最多返回的文章数。``None`` 时回退到当前配置的
            ``global_news_article_limit``。

    Returns:
        包含全球新闻文章的格式化字符串
    """
    config = get_config()
    if look_back_days is None:
        look_back_days = config["global_news_lookback_days"]
    if limit is None:
        limit = config["global_news_article_limit"]
    search_queries = config["global_news_queries"]

    curr_dt = datetime.strptime(as_of_date, "%Y-%m-%d")
    start_dt = curr_dt - relativedelta(days=look_back_days)
    start_date = start_dt.strftime("%Y-%m-%d")

    in_window_news = []
    seen_titles = set()

    for query in search_queries:
        found = yf_retry(lambda q=query: yf.Search(
            query=q,
            news_count=limit,
            enable_fuzzy_query=True,
        ).news)

        for article in found or []:
            # 先判窗口：limit 计的是本次运行可读的量，所以窗口外的文章
            # 不得占用预算，也不能让剩余搜索提前结束（#1356）。
            # 扁平文章按同一规则过滤，因此不会有任何未来新闻泄漏（#1007）。
            data = _extract_article_data(article)
            if not in_window(data["pub_date"], start_dt, curr_dt):
                continue
            if data["title"] and data["title"] not in seen_titles:
                seen_titles.add(data["title"])
                in_window_news.append(data)

        if len(in_window_news) >= limit:
            break

    news_str = _format_articles(in_window_news[:limit])

    # 窗口内什么都没落到 -> 如实说明，而不是返回正文为空的报告（#993）。
    if not news_str:
        # 结果是多次模糊搜索的合并，其时间戳证明不了连续覆盖；
        # 只以当前时点为准判断窗口。
        gap = coverage_gap((), start_date, as_of_date, "Yahoo Finance global news", "market news")
        return gap or f"No global news found between {start_date} and {as_of_date}"

    return f"## Global Market News, from {start_date} to {as_of_date}:\n\n{news_str}"
