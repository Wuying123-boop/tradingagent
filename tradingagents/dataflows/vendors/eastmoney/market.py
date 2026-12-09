"""东财股票：OHLCV、技术指标和价格窗口。

价格来自公开的日 K 端点，``fqt=1``（前复权，与 yfinance 的 ``auto_adjust``
是同一个复权思路）。A 股成交量以手为单位报告；这里转成股，
让成交量无论由哪家供应商服务都表示同一个东西。

加载函数返回与 Yahoo 加载函数相同形状的数据帧——``Date``、``Open``、``High``、
``Low``、``Close``、``Volume``——并交给 ``ohlcv_frame`` 里的共用规则：
分析日之后无行、不陈旧、为指标补齐缺口。
"""

from __future__ import annotations

import logging
import math
import os

import pandas as pd

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import NoMarketDataError, VendorError, VendorUnavailableError
from tradingagents.dataflows.formatting import price_text
from tradingagents.dataflows.indicators import (
    compute_indicator_values,
    render_indicator_series,
    validate_indicator,
)
from tradingagents.dataflows.ohlcv_frame import (
    _assert_ohlcv_not_stale,
    finalize_frame,
    read_cached_frame,
    write_cached_frame,
)
from tradingagents.dataflows.symbols import normalize_symbol, safe_ticker_component

from .common import KLINE_URLS, get_json_any
from .secids import secid_for

logger = logging.getLogger(__name__)

# 镜像主机放在 ``common`` 里，因为 secid 探测也需要它们：
# 报价/列表节点被重置时，kline 路径仍在应答。
_KLINE_URLS = KLINE_URLS
_KLINE_FIELDS = "f51,f52,f53,f54,f55,f56"   # 日期、开、收、高、低、量
_KLINE_LIMIT_DAYS = 365 * 5


def _fetch_klines(secid: str, begin: str, end: str) -> list[str]:
    """某个 secid 的原始 ``日期,开,收,高,低,量`` 行。"""
    payload = get_json_any(_KLINE_URLS, params={
        "secid": secid,
        "fields1": "f1,f2,f3",
        "fields2": _KLINE_FIELDS,
        "klt": 101,      # 日线
        "fqt": 1,        # 拆股/分红复权（前复权）
        "beg": begin,
        "end": end,
    })
    if payload.get("rc") not in (0, None):
        raise VendorUnavailableError(
            f"Eastmoney kline answered rc={payload.get('rc')}: {payload.get('msg') or ''}"
        )
    data = payload.get("data")
    rows = (data or {}).get("klines") if isinstance(data, dict) else None
    return list(rows or [])


def _frame_from_klines(rows: list[str], volume_multiplier: float = 1.0) -> pd.DataFrame:
    """把东财的行变成共用的 OHLCV 数据帧形状。"""
    records = []
    for row in rows:
        parts = str(row).split(",")
        if len(parts) < 6:
            continue
        date, open_, close, high, low, volume = parts[:6]
        try:
            numbers = [float(open_), float(high), float(low), float(close), float(volume)]
        except (TypeError, ValueError):
            continue
        if not math.isfinite(numbers[4]):   # 缺失的成交量就是没有成交量
            numbers[4] = 0.0
        records.append((date, numbers[0], numbers[1], numbers[2], numbers[3],
                        numbers[4] * volume_multiplier))
    return pd.DataFrame(
        records, columns=["Date", "Open", "High", "Low", "Close", "Volume"]
    )


def _volume_multiplier(canonical: str) -> float:
    """A 股 K 线以手为单位报告；graph 期望的是股。"""
    listing = cn_listing(canonical)
    return 100.0 if listing is not None and listing[0] in ("sh", "sz") else 1.0


def load_ohlcv_frame(symbol: str, as_of_date: str, fill_gaps: bool = True) -> pd.DataFrame:
    """从东财取 ``symbol`` 共用的 OHLCV 数据帧，缓存方式同 Yahoo。"""
    canonical = normalize_symbol(symbol)
    safe_symbol = safe_ticker_component(canonical)
    secid = secid_for(canonical)

    config = get_config()
    as_of_dt = pd.to_datetime(as_of_date).normalize()
    now = pd.Timestamp.today()
    begin = (now - pd.DateOffset(days=_KLINE_LIMIT_DAYS)).strftime("%Y%m%d")
    end = (now + pd.Timedelta(days=1)).strftime("%Y%m%d")

    os.makedirs(config["data_cache_dir"], exist_ok=True)
    data_file = os.path.join(config["data_cache_dir"], f"{safe_symbol}-EM-data.csv")

    data = read_cached_frame(data_file, as_of_dt, now)
    if data is None:
        rows = _fetch_klines(secid, begin, end)
        data = _frame_from_klines(rows, _volume_multiplier(canonical))
        if data.empty:
            raise NoMarketDataError(symbol, canonical, "no price rows from Eastmoney")
        write_cached_frame(data_file, data)

    return finalize_frame(data, symbol, canonical, as_of_date, fill_gaps=fill_gaps)


def get_stock_data(
    symbol: str,
    start_date: str,
    end_date: str,
) -> str:
    """按请求窗口返回 OHLCV，格式与 Yahoo 供应商的输出一致。"""
    canonical = normalize_symbol(symbol)
    secid = secid_for(canonical)

    begin = pd.to_datetime(start_date).strftime("%Y%m%d")
    end = pd.to_datetime(end_date).strftime("%Y%m%d")
    rows = _fetch_klines(secid, begin, end)
    frame = _frame_from_klines(rows, _volume_multiplier(canonical))

    if frame.empty:
        raise NoMarketDataError(
            symbol, canonical, f"no rows between {start_date} and {end_date}"
        )

    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    frame = frame.dropna(subset=["Date"]).sort_values("Date")
    frame = frame[frame["Date"] <= pd.to_datetime(end_date)]
    if frame.empty:
        raise NoMarketDataError(
            symbol, canonical, f"no rows between {start_date} and {end_date}"
        )

    _assert_ohlcv_not_stale(frame, end_date, symbol, canonical)

    for column in ("Open", "High", "Low", "Close"):
        frame[column] = frame[column].map(price_text)
    frame["Volume"] = frame["Volume"].round().astype("int64")
    frame["Date"] = frame["Date"].dt.strftime("%Y-%m-%d")

    label = canonical if canonical == symbol.upper() else f"{canonical} (from {symbol})"
    header = f"# Stock data for {label} from {start_date} to {end_date}\n"
    header += f"# Total records: {len(frame)}\n"
    header += "# Prices are split/dividend adjusted (Eastmoney 前复权)\n\n"

    return header + frame.to_csv(index=False)


def get_indicators(
    symbol: str,
    indicator: str,
    as_of_date: str,
    look_back_days: int,
) -> str:
    """某个指标最近若干期的数值，基于东财的 OHLCV 计算。"""
    validate_indicator(indicator)
    try:
        frame = load_ohlcv_frame(symbol, as_of_date)
    except VendorError:
        raise
    values = compute_indicator_values(frame, indicator)
    return render_indicator_series(indicator, as_of_date, look_back_days, values)
