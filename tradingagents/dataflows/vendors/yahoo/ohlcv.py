import logging
import os

import pandas as pd
import yfinance as yf

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.files import replace_file
from tradingagents.dataflows.ohlcv_frame import (
    MAX_OHLCV_STALE_DAYS,
    OHLCV_CACHE_TTL_SECONDS,
    _assert_ohlcv_not_stale,
    _cache_is_fresh,
    _clean_dataframe,
    _coerce_ohlcv_dates,
    _ensure_date_column,
    _fill_price_gaps,
    _local_midnight,
    _normalize_dates,
    finalize_frame,
)
from tradingagents.dataflows.symbols import normalize_symbol, safe_ticker_component
from tradingagents.dataflows.vendors.yahoo.common import chart_history, raise_for_empty, yf_retry

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_OHLCV_STALE_DAYS",
    "OHLCV_CACHE_TTL_SECONDS",
    "load_ohlcv",
    # 从 ``ohlcv_frame`` 重导出：整形规则原本住在这里，
    # 它们的测试（以及一个供应商模块的导入）仍从这个模块读取它们。
    "_assert_ohlcv_not_stale",
    "_cache_is_fresh",
    "_clean_dataframe",
    "_coerce_ohlcv_dates",
    "_ensure_date_column",
    "_fill_price_gaps",
    "_local_midnight",
    "_normalize_dates",
]


def load_ohlcv(symbol: str, as_of_date: str, fill_gaps: bool = True) -> pd.DataFrame:
    """带缓存的 OHLCV 数据拉取，并按分析日过滤以防未来函数。

    下载截至今天的 5 年数据并按代码缓存。后续调用复用缓存。
    as_of_date 之后的行会被过滤掉，回测永远不会看到未来价格。

    ``fill_gaps`` 会在缺口处向前携带价格，让指标在连续序列上计算。
    传 ``False`` 则按供应商报告的原始值读取，从未报告过的单元格保持为空。
    """
    # 先把经纪商/外汇代码（XAUUSD+ -> GC=F）解析为 Yahoo 的约定，
    # 再拒绝那种插值进缓存文件名会逃出缓存目录的值（如 ``../../tmp/x``）。
    canonical = normalize_symbol(symbol)
    safe_symbol = safe_ticker_component(canonical)

    config = get_config()
    as_of_dt = pd.to_datetime(as_of_date).normalize()

    # 每个代码一个缓存文件，保存截至今天的最新 5 年下载。
    # 文件名里的供应商名把 Yahoo 帧与东财帧区分开。
    now = pd.Timestamp.today()
    start_date = now - pd.DateOffset(years=5)
    start_str = start_date.strftime("%Y-%m-%d")
    # yfinance 的 ``end`` 是排他的；请求明天，这样 as_of_date 是今天时
    # 当天的行也能包含在内（#986）。未来函数仍由 finalize_frame 里的
    # as_of_date 过滤阻止。
    end_str = (now + pd.Timedelta(days=1)).strftime("%Y-%m-%d")

    os.makedirs(config["data_cache_dir"], exist_ok=True)
    data_file = os.path.join(
        config["data_cache_dir"],
        f"{safe_symbol}-YFin-data.csv",
    )

    # 如果之前的拉取失败（未知代码、临时限流），缓存文件可能为空。
    # 把空缓存/无列缓存当作未命中并重新拉取，而不是永远服务这个坏文件。
    data = None
    if os.path.exists(data_file):
        cached = pd.read_csv(data_file, on_bad_lines="skip", encoding="utf-8")
        if (
            not cached.empty
            and "Close" in cached.columns
            and _cache_is_fresh(data_file, as_of_dt, now)
        ):
            data = cached

    if data is None:
        # yf.download 会吞掉所有错误（包括限流）并返回空帧。
        # Ticker.history 会抛限流异常，所以用它并重试；限流耗尽时改走
        # Yahoo 的图表端点（同一份数据，普通请求即可）。
        try:
            downloaded = yf_retry(lambda: yf.Ticker(canonical).history(
                start=start_str,
                end=end_str,
                auto_adjust=True,
                actions=False,
            ))
        except VendorUnavailableError:
            logger.warning("yfinance unavailable for %s; using Yahoo's chart endpoint", canonical)
            downloaded = chart_history(canonical, start_str, end_str, auto_adjust=True)
        if downloaded is None:
            raise_for_empty(symbol, canonical, "price rows")
        downloaded = _ensure_date_column(downloaded.reset_index())
        # 只缓存真实数据——绝不落盘空帧。
        if downloaded.empty or "Close" not in downloaded.columns:
            raise_for_empty(symbol, canonical, "price rows")
        replace_file(data_file, lambda temp: downloaded.to_csv(temp, index=False, encoding="utf-8"))
        data = downloaded

    return finalize_frame(data, symbol, canonical, as_of_date, fill_gaps=fill_gaps)
