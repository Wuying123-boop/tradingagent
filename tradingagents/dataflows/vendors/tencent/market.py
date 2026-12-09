"""腾讯行情：A 股与港股的第二家国内 OHLCV 来源。

腾讯公开的 ``fqkline`` 端点一次请求即可提供 A 股和港股的日线（``qfq`` 前复权），
无需 key。当东财对密集调用限流时，它是兜底：数据帧形状与规则共用，
所以无论哪家供应商应答，指标和校验快照都照常工作。

这里不服务美股（腾讯的美股历史只返回一对 K 线），因此该供应商对美股
报告自己未配置，由路由降级到东财 / Yahoo。
"""

from __future__ import annotations

import logging
import os

import pandas as pd

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)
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

from .common import get_json

logger = logging.getLogger(__name__)

KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_HISTORY_BARS = 640   # 该端点的单次上限；约相当于 2.6 年


def tencent_symbol(ticker: str) -> str:
    """中国上市标的返回 ``sh600519`` / ``hk00700``。"""
    listing = cn_listing(normalize_symbol(ticker))
    if listing is None:
        raise VendorNotConfiguredError(
            f"Tencent serves A-share and Hong Kong prices, not {ticker!r}"
        )
    exchange, code = listing
    return f"{exchange}{code}"


def _volume_multiplier(canonical: str) -> float:
    listing = cn_listing(canonical)
    return 100.0 if listing is not None and listing[0] in ("sh", "sz") else 1.0


def _parse_rows(rows) -> pd.DataFrame:
    """行格式为 ``[日期, 开, 收, 高, 低, 量]``。"""
    records = []
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        date, open_, close, high, low, volume = row[:6]
        try:
            numbers = [float(open_), float(high), float(low), float(close), float(volume)]
        except (TypeError, ValueError):
            continue
        records.append((date, numbers[0], numbers[1], numbers[2], numbers[3], numbers[4]))
    return pd.DataFrame(records, columns=["Date", "Open", "High", "Low", "Close", "Volume"])


def _fetch_rows(symbol: str, start_date: str | None = None,
                end_date: str | None = None) -> list[list]:
    if start_date and end_date:
        param = f"{symbol},day,{start_date},{end_date},{_HISTORY_BARS},qfq"
    else:
        param = f"{symbol},day,,,{_HISTORY_BARS},qfq"
    payload = get_json(KLINE_URL, {"param": param})
    code = payload.get("code")
    if code not in (0, None):
        raise VendorUnavailableError(
            f"Tencent kline answered code={code}: {payload.get('msg') or ''}"
        )
    entry = (payload.get("data") or {}).get(symbol) or {}
    rows = entry.get("qfqday") or entry.get("day") or []
    return list(rows)


def load_ohlcv_frame(symbol: str, as_of_date: str, fill_gaps: bool = True) -> pd.DataFrame:
    """从腾讯取某个中国代码共用的 OHLCV 数据帧，带缓存。"""
    canonical = normalize_symbol(symbol)
    safe_symbol = safe_ticker_component(canonical)
    tx_symbol = tencent_symbol(canonical)

    config = get_config()
    as_of_dt = pd.to_datetime(as_of_date).normalize()
    now = pd.Timestamp.today()

    os.makedirs(config["data_cache_dir"], exist_ok=True)
    data_file = os.path.join(config["data_cache_dir"], f"{safe_symbol}-TX-data.csv")

    data = read_cached_frame(data_file, as_of_dt, now)
    if data is None:
        rows = _fetch_rows(tx_symbol)
        data = _parse_rows(rows)
        if data.empty:
            raise NoMarketDataError(symbol, canonical, "no price rows from Tencent")
        data["Volume"] = data["Volume"] * _volume_multiplier(canonical)
        write_cached_frame(data_file, data)

    return finalize_frame(data, symbol, canonical, as_of_date, fill_gaps=fill_gaps)


def get_stock_data(symbol: str, start_date: str, end_date: str) -> str:
    """按请求窗口返回 OHLCV，格式与其他供应商的输出一致。"""
    canonical = normalize_symbol(symbol)
    tx_symbol = tencent_symbol(canonical)

    rows = _fetch_rows(tx_symbol, start_date, end_date)
    frame = _parse_rows(rows)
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

    frame["Volume"] = (frame["Volume"] * _volume_multiplier(canonical)).round().astype("int64")
    for column in ("Open", "High", "Low", "Close"):
        frame[column] = frame[column].map(price_text)
    frame["Date"] = frame["Date"].dt.strftime("%Y-%m-%d")

    label = canonical if canonical == symbol.upper() else f"{canonical} (from {symbol})"
    header = f"# Stock data for {label} from {start_date} to {end_date}\n"
    header += f"# Total records: {len(frame)}\n"
    header += "# Prices are split/dividend adjusted (Tencent 前复权)\n\n"
    return header + frame.to_csv(index=False)


def get_indicators(symbol: str, indicator: str, as_of_date: str,
                   look_back_days: int) -> str:
    validate_indicator(indicator)
    try:
        frame = load_ohlcv_frame(symbol, as_of_date)
    except VendorError:
        raise
    values = compute_indicator_values(frame, indicator)
    return render_indicator_series(indicator, as_of_date, look_back_days, values)
