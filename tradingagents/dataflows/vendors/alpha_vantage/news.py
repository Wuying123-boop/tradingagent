
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import withhold_undisclosed_trades
from tradingagents.dataflows.vendors.alpha_vantage.common import (
    _make_api_request,
    format_datetime_for_api,
)


def get_news(ticker, start_date, end_date) -> dict[str, str] | str:
    """返回全球顶级新闻来源的实时与历史市场新闻和情绪数据。

    覆盖股票、加密货币、外汇，以及财政政策、并购、IPO 等主题。

    Args:
        ticker: 新闻文章对应的股票代码。
        start_date: 新闻搜索的起始日期。
        end_date: 新闻搜索的结束日期。

    Returns:
        包含新闻情绪数据的字典或 JSON 字符串。
    """

    # 不设 limit 时该端点返回 50 篇文章，每篇还带按 ticker 的情绪数组，
    # 全部都会进入 prompt。
    params = {
        "tickers": ticker,
        "time_from": format_datetime_for_api(start_date),
        "time_to": format_datetime_for_api(end_date, end_of_day=True),
        "limit": str(get_config()["news_article_limit"]),
    }

    return _make_api_request("NEWS_SENTIMENT", params)


def get_global_news(as_of_date, look_back_days: int | None = None, limit: int | None = None) -> dict[str, str] | str:
    """返回不做 ticker 专属过滤的全球市场新闻和情绪数据。

    覆盖金融市场、经济等宽泛市场主题。

    Args:
        as_of_date: 当前日期，yyyy-mm-dd 格式。
        look_back_days: 回溯天数；``None`` 使用当前配置的
            ``global_news_lookback_days``。
        limit: 最多文章数；``None`` 使用当前配置的
            ``global_news_article_limit``。

    Returns:
        包含全球新闻情绪数据的字典或 JSON 字符串。
    """
    from datetime import datetime, timedelta

    config = get_config()
    if look_back_days is None:
        look_back_days = config["global_news_lookback_days"]
    if limit is None:
        limit = config["global_news_article_limit"]

    curr_dt = datetime.strptime(as_of_date, "%Y-%m-%d")
    start_dt = curr_dt - timedelta(days=look_back_days)
    start_date = start_dt.strftime("%Y-%m-%d")

    params = {
        "topics": "financial_markets,economy_macro,economy_monetary",
        "time_from": format_datetime_for_api(start_date),
        "time_to": format_datetime_for_api(as_of_date, end_of_day=True),
        "limit": str(limit),
    }

    return _make_api_request("NEWS_SENTIMENT", params)


def get_insider_transactions(symbol: str, as_of_date: str | None = None) -> dict[str, str] | str:
    """返回关键利益相关者最新与历史的内部人交易。

    覆盖创始人、高管、董事会成员等的交易。

    Args:
        symbol: ticker 代码。例如："IBM"。
        as_of_date: 分析日期（yyyy-mm-dd）；过去的日期会扣留这些数据。

    Returns:
        包含内部人交易数据的字典或 JSON 字符串。
    """

    withheld = withhold_undisclosed_trades(as_of_date, symbol)
    if withheld:
        return withheld
    return _make_api_request("INSIDER_TRANSACTIONS", {"symbol": symbol})
