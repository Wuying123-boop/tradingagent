import logging
from datetime import datetime
from typing import Annotated

import pandas as pd
import yfinance as yf
from dateutil.relativedelta import relativedelta
from stockstats import wrap

from tradingagents.dataflows.errors import NoMarketDataError, VendorError, VendorUnavailableError
from tradingagents.dataflows.indicators import (
    compute_indicator_values,
    render_indicator_series,
    validate_indicator,
)
from tradingagents.dataflows.symbols import normalize_symbol
from tradingagents.dataflows.vendors.yahoo.common import (
    chart_history,
    price_text,
    raise_for_empty,
    yf_retry,
)
from tradingagents.dataflows.vendors.yahoo.ohlcv import _assert_ohlcv_not_stale, load_ohlcv

logger = logging.getLogger(__name__)


def get_YFin_data_online(
    symbol: Annotated[str, "ticker symbol of the company"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
):

    datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")

    # 把经纪商/外汇代码解析为 Yahoo 的约定（XAUUSD+ -> GC=F）。
    canonical = normalize_symbol(symbol)

    # yfinance 把 ``end`` 当作排他，所以会丢掉请求的 end_date 行
    # （当 end_date 是今天时连当天也丢）。请求比 end_date 多一天，
    # 让请求区间真正包含端界（#986/#987）。
    end_inclusive = (end_dt + relativedelta(days=1)).strftime("%Y-%m-%d")
    try:
        data = yf_retry(lambda: yf.Ticker(canonical).history(start=start_date, end=end_inclusive))
    except VendorUnavailableError:
        # yfinance 按 IP 限流（HTTP 429）时连行情一起失败；图表端点用普通请求
        # 仍然应答，读的是同一份数据。
        logger.warning("yfinance unavailable for %s; using Yahoo's chart endpoint", canonical)
        data = chart_history(canonical, start_date, end_date)

    # 空结果意味着代码未知/已退市。抛类型化错误而不是返回一段文字：
    # 路由层会把它变成单一的、无歧义的“无数据”信号，
    # 这样 agent 永远不会编造价格。
    if data is None or data.empty:
        raise_for_empty(symbol, canonical, f"rows between {start_date} and {end_date}")

    # 去除索引上的时区信息，使输出更干净
    if data.index.tz is not None:
        data.index = data.index.tz_localize(None)

    # 在格式化为报告之前拒绝陈旧的数据帧（例如一年前的残缺响应）。
    # 抛 NoMarketDataError，路由会把它变成一个清晰的不可用信号（#1021）。
    _assert_ohlcv_not_stale(data, end_date, symbol, canonical)

    for col in ("Open", "High", "Low", "Close", "Adj Close"):
        if col in data.columns:
            data[col] = data[col].map(price_text, na_action="ignore")

    csv_string = data.to_csv()

    # 解析后的代码与输入不同时在标签里写明，让读者看到定价的是哪个标的。
    label = canonical if canonical == symbol.upper() else f"{canonical} (from {symbol})"
    header = f"# Stock data for {label} from {start_date} to {end_date}\n"
    header += f"# Total records: {len(data)}\n\n"

    return header + csv_string


def get_stock_stats_indicators_window(
    symbol: Annotated[str, "ticker symbol of the company"],
    indicator: Annotated[str, "technical indicator to get the analysis and report of"],
    as_of_date: Annotated[
        str, "The current trading date you are trading on, YYYY-mm-dd"
    ],
    look_back_days: Annotated[int, "how many days to look back"],
) -> str:

    validate_indicator(indicator)

    end_date = as_of_date
    as_of_dt = datetime.strptime(as_of_date, "%Y-%m-%d")
    before = as_of_dt - relativedelta(days=look_back_days)

    # 优化：只取一次行情数据，一次算出所有日期的指标
    try:
        values = compute_indicator_values(load_ohlcv(symbol, as_of_date), indicator)
    except VendorError:
        raise  # 代码未知/已退市——交给路由发出哨兵
    except Exception as e:
        logger.warning("Bulk stockstats fetch failed, falling back per-day: %s", e)
        # 回退到原实现：批量方法失败时逐日计算
        values = {}
        current_dt = as_of_dt
        while current_dt >= before:
            date_str = current_dt.strftime("%Y-%m-%d")
            values[date_str] = get_stockstats_indicator(symbol, indicator, date_str)
            current_dt = current_dt - relativedelta(days=1)

    return render_indicator_series(indicator, end_date, look_back_days, values)


def get_stockstats_indicator(
    symbol: Annotated[str, "ticker symbol of the company"],
    indicator: Annotated[str, "technical indicator to get the analysis and report of"],
    as_of_date: Annotated[
        str, "The current trading date you are trading on, YYYY-mm-dd"
    ],
) -> str:

    as_of_dt = datetime.strptime(as_of_date, "%Y-%m-%d")
    as_of_date = as_of_dt.strftime("%Y-%m-%d")

    try:
        indicator_value = get_stock_stats(
            symbol,
            indicator,
            as_of_date,
        )
    except VendorError:
        raise  # 代码未知/已退市——交给路由发出哨兵
    except Exception as e:
        # 空字符串在指标表里会渲染成“2026-05-08: ”，读起来像当天没有值
        # 而不是读取失败。抛异常，让路由试下一家供应商或报告该序列不可用。
        raise NoMarketDataError(
            symbol, symbol, f"{indicator} could not be read for {as_of_date}: {e}"
        ) from e

    return str(indicator_value)


def get_closes(symbol: str, start_date: str, end_date: str) -> pd.Series:
    """从 ``start_date`` 到 ``end_date``（不含）的每日收盘价。"""
    canonical = normalize_symbol(symbol)
    history = yf_retry(lambda: yf.Ticker(canonical).history(start=start_date, end=end_date))
    return history["Close"] if history is not None and "Close" in history else pd.Series(dtype=float)


def get_stock_stats(
    symbol: Annotated[str, "ticker symbol for the company"],
    indicator: Annotated[
        str, "quantitative indicators based off of the stock data for the company"
    ],
    as_of_date: Annotated[
        str, "curr date for retrieving stock price data, YYYY-mm-dd"
    ],
):
    data = load_ohlcv(symbol, as_of_date)
    df = wrap(data)
    df["Date"] = df["Date"].dt.strftime("%Y-%m-%d")
    as_of_str = pd.to_datetime(as_of_date).strftime("%Y-%m-%d")

    df[indicator]  # 触发 stockstats 计算该指标
    matching_rows = df[df["Date"].str.startswith(as_of_str)]

    if not matching_rows.empty:
        indicator_value = matching_rows[indicator].values[0]
        return indicator_value
    else:
        return "N/A: Not a trading day (weekend or holiday)"
