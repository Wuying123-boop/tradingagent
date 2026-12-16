"""Ticker 与日期的解析，复用数据层的规范代码。

Web 端不再依赖已移除的 CLI 包，这里只保留它实际用到的三件事：
把输入规范成 Yahoo symbol、判断资产类型、校验分析日期。
"""

from __future__ import annotations

import datetime
from enum import StrEnum

from tradingagents.dataflows.symbols import normalize_symbol, safe_ticker_component

TICKER_INPUT_EXAMPLES = "SPY, 0700.HK, BTC-USD"
CRYPTO_SUFFIXES = ("-USD", "-USDT", "-USDC")


class AssetType(StrEnum):
    STOCK = "stock"
    CRYPTO = "crypto"


def normalize_ticker_symbol(ticker: str) -> str:
    """把用户输入解析为数据层使用的规范 symbol。"""
    try:
        return normalize_symbol(ticker)
    except Exception:   # 数据层不可用时退回简单大写
        return ticker.strip().upper()


def is_valid_ticker_input(value: str) -> bool:
    """ticker 是否能解析为安全的 symbol（空输入由下游默认处理）。"""
    if not value.strip():
        return True
    try:
        safe_ticker_component(normalize_ticker_symbol(value))
    except ValueError:
        return False
    return True


def parse_ticker(value: str) -> str:
    """命令行/对话给出的 ticker，转为规范形式；空白或格式错误则拒绝。"""
    if not value.strip() or not is_valid_ticker_input(value):
        raise ValueError(f"not a ticker symbol: {value!r} (e.g. {TICKER_INPUT_EXAMPLES})")
    return normalize_ticker_symbol(value)


def detect_asset_type(ticker: str) -> AssetType:
    """按规范 symbol 分类：已知加密后缀视为 crypto。"""
    canonical = normalize_ticker_symbol(ticker)
    if canonical.endswith(CRYPTO_SUFFIXES):
        return AssetType.CRYPTO
    return AssetType.STOCK


def parse_analysis_date(value: str) -> str:
    """分析日期，格式 YYYY-MM-DD，且不能晚于今天。"""
    try:
        day = datetime.datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"not a date: {value!r}; use YYYY-MM-DD") from None
    if day > datetime.date.today():
        raise ValueError(f"{value} is in the future")
    return day.isoformat()
