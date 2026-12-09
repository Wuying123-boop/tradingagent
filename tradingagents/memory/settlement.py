"""结算历史决策：决策的持有窗口交易完毕后，对照基准为其打分，
并把反思记入记忆日志。"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pandas as pd

from tradingagents.dataflows.symbols import normalize_symbol
from tradingagents.dataflows.vendors.yahoo.market import get_closes

logger = logging.getLogger(__name__)


def resolve_benchmark(ticker: str, config: dict) -> str:
    """为 ``ticker`` 的 alpha 计算选定基准 ticker。

    设置了 ``config["benchmark_ticker"]`` 时它覆盖一切；否则按后缀映射匹配
    ticker 的交易所后缀（例如东京为 ``.T``）。没有点后缀的美股 ticker
    落到空前缀条目（默认 SPY）。无法识别的后缀——包括 ``BRK.B`` 这类
    带点的美股——也使用空前缀条目。收益按百分比比较，各自以本币计。
    """

    explicit = config.get("benchmark_ticker")
    if explicit:
        # 与分析目标 ticker 相同的别名映射；映射不到的别名取不到价格，
        # 决策会永远停在待结算。
        return normalize_symbol(explicit)
    benchmark_map = config.get("benchmark_map", {})
    ticker_upper = normalize_symbol(ticker)
    for suffix, benchmark in benchmark_map.items():
        if suffix and ticker_upper.endswith(suffix.upper()):
            return benchmark
    return benchmark_map.get("", "SPY")


def _now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


def _by_day(closes):
    """按 K 线所属自然日取最终收盘价，缺失的收盘价丢弃。

    Yahoo 把日线时间戳记在其市场时区的午夜（币为 UTC，SPY 为纽约），
    所以两条序列在日期上对齐而非时刻上。缺失或非正的收盘价根本不是价格，
    不是可用于打分的 K 线。今天（按市场时区）的 K 线还是仍在交易的
    时段：其收盘价是实时价，因此不参与打分。
    """
    closes = closes[closes > 0]
    tz = getattr(closes.index, "tz", None)
    if not closes.empty:
        closes = closes[closes.index.date < _now().tz_convert(tz).date()]
    return closes if tz is None else closes.tz_localize(None)


def fetch_returns(
    ticker: str, trade_date: str, holding_days: int = 5,
    benchmark: str = "SPY",
) -> tuple[float | None, float | None, int | None, str | None]:
    """取 ticker 在 trade_date 之后 holding_days 内的原始收益与 alpha 收益。

    仓位在 ``trade_date`` 之后的第一个收盘价建立：标为 ``trade_date``
    的一次运行读到的是当日收盘后发布的新闻（#1518）。

    ``benchmark`` 是用作 alpha 基准的指数（由调用方经
    ``resolve_benchmark`` 解析）。返回 ``(raw_return, alpha_return,
    holding_days, resolution_date)``——其中 ``resolution_date`` 是所用最后
    一根价格 K 线的日期，即结果何时已知（#1251）——或当完整持有窗口
    尚未交易完毕时返回 ``(None, None, None, None)``（#1169）。获取或读取
    价格失败时会抛出，由调用方报告。
    """
    start = datetime.strptime(trade_date, "%Y-%m-%d")
    today = _now().tz_localize(None).normalize()
    # 入场 K 线与 holding_days 个后续交易时段均在决策日之后、今天之前收盘，
    # 并为 UTC 以东的市场多留一天余量：在此之前窗口不可能交易完毕，
    # 也就不请求任何价格。
    if (today - start).days < holding_days + 1:
        return None, None, None, None
    # holding_days 数的是入场时段之后的交易天数，因此按它们占据的日历跨度
    # 请求数据（每 5 个交易日约 7 个自然日），再为假期多留一周。
    end = start + timedelta(days=round((holding_days + 1) * 7 / 5) + 7)
    # 从一周前开始取，使基准在入场日当天或之前有收盘价。
    bench_start = (start - timedelta(days=7)).strftime("%Y-%m-%d")

    def closes(until):
        # 分析所定价工具的收盘价（XAUUSD -> GC=F， #984），
        # 从决策日之后的第一个时段开始。
        stock = _by_day(get_closes(ticker, trade_date, until.strftime("%Y-%m-%d")))
        return stock[stock.index > start], _by_day(get_closes(benchmark, bench_start, until.strftime("%Y-%m-%d")))

    def traded(stock, bench):
        return len(stock) > holding_days and not bench.empty and bench.index[-1] >= stock.index[holding_days]

    stock, bench = closes(end)
    # 窗口已过却仍未交易完毕，说明停市时间超过了为假期预留的一周
    # （全国性假日、停牌）：改为请求到今天为止的数据。
    if not traded(stock, bench) and end < today:
        stock, bench = closes(today + timedelta(days=1))

    # 要求完整持有窗口已交易完毕。尚未交易完毕时的重跑会让条目保持待结算，
    # 留待下次运行重试，而不是用不成熟的阶段性收益提前结算（#1169）。
    if len(stock) <= holding_days:
        return None, None, None, None
    entry, exit_ = stock.index[0], stock.index[holding_days]
    # 窗口以股票自身的交易时段为准；基准在两端各取其最后收盘价，
    # 因此即使交易日历不同（币周末也交易，指数不交易），两个收益覆盖的
    # 日期仍一致。基准必须已交易到出场日，否则其在出场日的收盘价
    # 还可能变动。
    if bench.empty or bench.index[0] > entry or bench.index[-1] < exit_:
        return None, None, None, None

    raw = float((stock.iloc[holding_days] - stock.iloc[0]) / stock.iloc[0])
    bench_entry, bench_exit = bench.asof(entry), bench.asof(exit_)
    bench_ret = float((bench_exit - bench_entry) / bench_entry)
    alpha = raw - bench_ret
    # 用到的每个收盘价在出场日都已已知：这是注入教训的点时间截止日
    # （#1251）。
    resolution_date = exit_.strftime("%Y-%m-%d")
    return raw, alpha, holding_days, resolution_date


@dataclass
class Settlement:
    """一次结算批次做了什么：已结算的决策与结算不了的决策。"""

    settled: list[tuple[str, str]] = field(default_factory=list)        # (ticker, 日期)
    failed: list[tuple[str, str, str]] = field(default_factory=list)    # (ticker, 日期, 原因)


def settle_pending(ticker: str, memory_log, reflector, config: dict, wait: bool = True) -> Settlement:
    """结算 ``ticker`` 中持有窗口已交易完毕的待结算决策。

    每个日志同时只跑一个批次（``memory_log.settling()``），让共享日志的
    多次运行不会为同一反思重复付费。每个结果在其反思完成后就写入，
    因此中断的批次会保留已完成的部分。窗口尚未交易完毕的条目跳过；
    拿不到价格或反思的条目保持待结算，并报告为失败。
    ``wait=False`` 时，已在别处运行的批次就让它去做。
    """
    result = Settlement()
    with memory_log.settling(wait=wait) as held:
        if not held:
            return result
        pending = [e for e in memory_log.get_pending_entries() if e["ticker"] == ticker]
        if not pending:
            return result
        benchmark = resolve_benchmark(ticker, config)
        for entry in pending:
            try:
                raw, alpha, days, resolution_date = fetch_returns(
                    ticker, entry["date"], config.get("holding_period_days", 5), benchmark=benchmark,
                )
            except Exception as exc:
                logger.warning("Prices for settling %s on %s were unavailable: %s", ticker, entry["date"], exc)
                result.failed.append((ticker, entry["date"], f"prices unavailable: {exc}"))
                continue
            if raw is None:
                continue  # 持有窗口尚未交易完毕：下次运行再试
            try:
                reflection = reflector.reflect_on_final_decision(
                    final_decision=entry.get("decision", ""),
                    raw_return=raw,
                    alpha_return=alpha,
                    benchmark_name=benchmark,
                    holding_days=days,
                )
            except Exception as exc:
                # 反思会调用 LLM 供应商：瞬时失败只让该条目留到下一批次
                # 重试，而不中断分析。
                logger.warning("Reflection failed for %s on %s: %s", ticker, entry["date"], exc)
                result.failed.append((ticker, entry["date"], f"reflection failed: {exc}"))
                continue
            if memory_log.update_with_outcome(ticker, entry["date"], raw, alpha, days, reflection,
                                              resolution_date=resolution_date):
                result.settled.append((ticker, entry["date"]))
    return result


def settle_all_pending(memory_log, reflector, config: dict, wait: bool = True) -> Settlement:
    """结算所有 ticker 中持有窗口已交易完毕的待结算决策（#1445）。

    一次运行只结算自己的 ticker；不再被分析的 ticker 的决策否则会
    一直待结算，它们的教训也进不了后续运行。
    """
    result = Settlement()
    for ticker in dict.fromkeys(e["ticker"] for e in memory_log.get_pending_entries()):
        done = settle_pending(ticker, memory_log, reflector, config, wait=wait)
        result.settled.extend(done.settled)
        result.failed.extend(done.failed)
    return result
