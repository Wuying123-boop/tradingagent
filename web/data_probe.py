"""A bounded pre-run check that the run's price vendors actually answer.

Before an analysis spends minutes of model time, one ``get_stock_data`` call
through the run's own vendor chain establishes whether market data is reachable
at all. A sentinel, an exception, or a timeout means every analyst would work
from ``DATA_UNAVAILABLE`` from the first step, so the page declines the run and
says why instead. The call runs inside ``run_config`` so it reads the same
vendors the engine will read, without touching the process-wide config.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

import pandas as pd

from tradingagents.dataflows.config import run_config
from tradingagents.dataflows.router import route_to_vendor
from tradingagents.dataflows.symbols import normalize_symbol

log = logging.getLogger(__name__)

PROBE_LOOKBACK_DAYS = 14
PROBE_TIMEOUT_SECONDS = 45.0


def _probe_reason(text: str) -> str | None:
    """None for a usable answer, else a short reason in the page's language."""
    stripped = (text or "").strip()
    if not stripped:
        return "行情数据源返回了空结果。"
    if stripped.startswith("NO_DATA_AVAILABLE"):
        return "没有取到该标的的行情：代码可能无效、已退市，或数据源不覆盖该市场。"
    if stripped.startswith("DATA_UNAVAILABLE"):
        return "行情数据源暂时不可用（网络不可达或请求被限流）。"
    return None


def probe_price_data(ticker: str, trade_date: str, config: dict,
                     timeout: float = PROBE_TIMEOUT_SECONDS) -> str | None:
    """None when the run's price chain answers, else a short failure reason."""
    symbol = normalize_symbol(ticker)
    end = pd.to_datetime(trade_date).normalize()
    start = end - timedelta(days=PROBE_LOOKBACK_DAYS)
    result: dict = {}

    def work() -> None:
        try:
            with run_config(config):
                result["text"] = route_to_vendor(
                    "get_stock_data",
                    symbol,
                    start.strftime("%Y-%m-%d"),
                    end.strftime("%Y-%m-%d"),
                )
        except Exception as exc:
            result["error"] = exc

    worker = threading.Thread(target=work, daemon=True, name="ta-web-data-probe")
    worker.start()
    worker.join(timeout)

    if worker.is_alive():
        log.warning("data probe for %s timed out after %.0fs", ticker, timeout)
        return f"行情数据源在 {timeout:.0f} 秒内没有响应。"
    error = result.get("error")
    if error is not None:
        log.warning("data probe for %s failed: %s", ticker, error)
        return f"行情数据源调用失败：{error}"
    reason = _probe_reason(str(result.get("text") or ""))
    if reason is not None:
        log.warning("data probe for %s: %s", ticker, reason)
    return reason
