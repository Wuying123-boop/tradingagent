"""通过已配置的 ``core_stock_apis`` 链加载 OHLCV 数据帧。

返回文本的工具走 ``router.route_to_vendor``。少数消费者需要数据帧本身而不是
渲染好的报告——比如市场分析师的校验快照——并且它们必须看到与价格工具相同的
供应商。这个分发函数就是那个接缝：按已配置的链依次尝试，由各供应商的类型化
错误决定是否继续往下走。
"""

from __future__ import annotations

import logging

import pandas as pd

from tradingagents.dataflows.errors import (
    VendorError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)

logger = logging.getLogger(__name__)


def _frame_loaders() -> dict:
    """供应商名 -> 数据帧加载函数，只在某次运行需要时才导入。"""
    from tradingagents.dataflows.vendors.eastmoney.market import load_ohlcv_frame as load_eastmoney
    from tradingagents.dataflows.vendors.tencent.market import load_ohlcv_frame as load_tencent
    from tradingagents.dataflows.vendors.yahoo.ohlcv import load_ohlcv as load_yahoo

    return {
        "yfinance": load_yahoo,
        "eastmoney": load_eastmoney,
        "tencent": load_tencent,
    }


def load_ohlcv(symbol: str, as_of_date: str, fill_gaps: bool = True) -> pd.DataFrame:
    """从已配置的核心链取 ``symbol`` 的 OHLCV 数据帧。

    服务不了该代码的供应商会被跳过；若全都不行，抛出最后一个错误
    （传输失败仍保持 ``VendorUnavailableError``，以便调用方报告“不可用”
    而不是一个价格）。
    """
    from tradingagents.dataflows.router import get_vendor

    configured = str(get_vendor("core_stock_apis", "get_stock_data") or "default")
    explicit = [name.strip() for name in configured.split(",") if name.strip() and name.strip() != "default"]
    loaders = _frame_loaders()
    chain = explicit if explicit else list(loaders)

    usable = [name for name in chain if name in loaders]
    if not usable:
        raise VendorNotConfiguredError(
            f"No configured vendor can load an OHLCV frame for {symbol!r} "
            f"(configured: {configured})"
        )

    last_error: Exception | None = None
    for name in usable:
        try:
            return loaders[name](symbol, as_of_date, fill_gaps=fill_gaps)
        except VendorError as exc:
            logger.warning("Vendor %r could not load OHLCV for %s: %s; trying next.", name, symbol, exc)
            last_error = exc
        except Exception as exc:   # noqa: BLE001 - 换下一家供应商，但保留可见性
            logger.warning("Vendor %r failed loading OHLCV for %s: %s", name, symbol, exc)
            last_error = VendorUnavailableError(
                f"OHLCV load failed in vendor {name!r}: {type(exc).__name__}"
            )

    raise last_error or VendorNotConfiguredError(f"No vendor could load OHLCV for {symbol!r}")
