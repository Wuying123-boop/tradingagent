"""新浪行情：A 股 OHLCV 的第三家国内来源（东财、腾讯之后的兜底）。

新浪公开的 K 线接口一次返回最多 1023 根日线，**不做复权**。它只服务
A 股：港股与美股的同类接口已下线（返回 ``Service not valid``），因此那些
代码报告为未配置，由路由继续降级。

未复权序列在除权除息日会有台阶，所以只作为 A 股行情的最后兜底，并在输出
里明确标注。腾讯（``qfq`` 前复权）是 ``cn`` 预设的第一选择。
"""

from __future__ import annotations

import logging
import os

import pandas as pd
import requests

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

logger = logging.getLogger(__name__)

PAGE_URL = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
# 该端点的单次上限：再大的 datalen 返回字面量 ``null``。
_MAX_BARS = 1023
# 交易日约占自然日的 70%；多要一些，避免请求窗口被截断。
_BARS_PER_DAY = 0.72
_BARS_SLACK = 30


def sina_symbol(ticker: str) -> tuple[str, str]:
    """``(canonical, "sh600519"|"sz000001")``；非 A 股报告为未配置。"""
    canonical = normalize_symbol(ticker)
    listing = cn_listing(canonical)
    if listing is None or listing[0] not in ("sh", "sz"):
        raise VendorNotConfiguredError(
            f"Sina Finance serves A-share prices, not {canonical!r}"
        )
    exchange, code = listing
    return canonical, f"{exchange}{code}"


def _fetch_rows(sina_code: str, bars: int) -> list[dict]:
    try:
        response = requests.get(
            PAGE_URL,
            params={"symbol": sina_code, "scale": 240, "ma": "no", "datalen": bars},
            headers={"User-Agent": _USER_AGENT, "Referer": "https://finance.sina.com.cn/"},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise VendorUnavailableError(
            f"Sina Finance request failed: {type(exc).__name__}"
        ) from exc
    except ValueError as exc:
        raise VendorUnavailableError("Sina Finance answered with non-JSON content") from exc
    if not isinstance(payload, list):
        raise VendorUnavailableError("Sina Finance answered with no price rows")
    return payload


def _frame_from_rows(rows: list[dict]) -> pd.DataFrame:
    records = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            records.append((
                pd.to_datetime(row["day"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                float(row["volume"]),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return pd.DataFrame(records, columns=["Date", "Open", "High", "Low", "Close", "Volume"])


def _bars_for(start_date: str) -> int:
    """覆盖 ``start_date`` 至今所需的 K 线根数，封顶端点上限。"""
    try:
        elapsed = (pd.Timestamp.today().normalize() - pd.to_datetime(start_date)).days
    except (TypeError, ValueError):
        elapsed = 0
    return max(1, min(_MAX_BARS, int(elapsed * _BARS_PER_DAY) + _BARS_SLACK))


def load_ohlcv_frame(symbol: str, as_of_date: str, fill_gaps: bool = True) -> pd.DataFrame:
    """从新浪取 ``symbol`` 的 OHLCV 数据帧（未复权），缓存方式同 Yahoo。"""
    canonical, sina_code = sina_symbol(symbol)
    safe_symbol = safe_ticker_component(canonical)

    config = get_config()
    as_of_dt = pd.to_datetime(as_of_date).normalize()
    now = pd.Timestamp.today()

    os.makedirs(config["data_cache_dir"], exist_ok=True)
    data_file = os.path.join(config["data_cache_dir"], f"{safe_symbol}-SINA-data.csv")

    data = read_cached_frame(data_file, as_of_dt, now)
    if data is None:
        frame = _frame_from_rows(_fetch_rows(sina_code, _MAX_BARS))
        if frame.empty:
            raise NoMarketDataError(symbol, canonical, "no price rows from Sina Finance")
        write_cached_frame(data_file, frame)
        data = frame

    return finalize_frame(data, symbol, canonical, as_of_date, fill_gaps=fill_gaps)


def get_stock_data(symbol: str, start_date: str, end_date: str) -> str:
    """按请求窗口返回 OHLCV；与其它行情供应商同样的表格形状。"""
    canonical, sina_code = sina_symbol(symbol)
    frame = _frame_from_rows(_fetch_rows(sina_code, _bars_for(start_date)))

    if frame.empty:
        raise NoMarketDataError(symbol, canonical, f"no rows between {start_date} and {end_date}")

    frame = frame[
        (frame["Date"] >= pd.to_datetime(start_date))
        & (frame["Date"] <= pd.to_datetime(end_date))
    ].sort_values("Date")
    if frame.empty:
        raise NoMarketDataError(symbol, canonical, f"no rows between {start_date} and {end_date}")

    _assert_ohlcv_not_stale(frame, end_date, symbol, canonical)

    for column in ("Open", "High", "Low", "Close"):
        frame[column] = frame[column].map(price_text)
    frame["Volume"] = frame["Volume"].round().astype("int64")
    frame["Date"] = frame["Date"].dt.strftime("%Y-%m-%d")

    label = canonical if canonical == symbol.upper() else f"{canonical} (from {symbol})"
    header = f"# Stock data for {label} from {start_date} to {end_date}\n"
    header += f"# Total records: {len(frame)}\n"
    header += "# Prices are UNADJUSTED (Sina raw); prefer Tencent/Eastmoney adjusted series\n\n"
    return header + frame.to_csv(index=False)


def get_indicators(
    symbol: str,
    indicator: str,
    as_of_date: str,
    look_back_days: int,
) -> str:
    """某个技术指标最近若干期的数值，基于新浪的 OHLCV 计算。"""
    validate_indicator(indicator)
    try:
        frame = load_ohlcv_frame(symbol, as_of_date)
    except VendorError:
        raise
    values = compute_indicator_values(frame, indicator)
    return render_indicator_series(indicator, as_of_date, look_back_days, values)
