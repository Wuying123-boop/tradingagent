"""AKQuant POC：用同一套周度权重对比「现有简化回放」与「AKQuant 回测」。

这个脚本不改动生产代码，只做三件事：

1. 取（或合成）Adaptive Rotation 全宇宙的日线 OHLCV，聚合成周线；
2. 用包内的 Adaptive Rotation 引擎逐周生成目标权重表；
3. 分别用现有简化回放（周收益加权）和 AKQuant 回测跑同一套权重，
   打印收益、Sharpe、回撤等指标及差异。

用法（在项目根目录，conda 环境已安装 akquant）：

    python scripts/akquant_poc.py --source synthetic
    python scripts/akquant_poc.py --source market --years 2

注意：
- synthetic 模式完全离线，用于验证 AKQuant 集成机制与指标口径；
- market 模式走现有数据层（Yahoo），受网络/限流影响，失败会列出缺失标的；
- AKQuant 0.4.20 使用 ``fill_policy`` 而不是已废弃的 ``execution_mode``。
"""

from __future__ import annotations

import argparse
import json
import math
import tempfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from tradingagents.quant_factor import engine_adapter
from tradingagents.quant_factor.backtest import restrict_schedule

TZ = "America/New_York"
BARS_PER_YEAR = 52.0
WARMUP_WEEKS = 27


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------


def synthetic_daily(
    symbols: list[str], start: pd.Timestamp, end: pd.Timestamp, seed: int
) -> dict[str, pd.DataFrame]:
    """确定性的随机漫步日线，足以驱动引擎的市场状态判断。"""
    dates = pd.bdate_range(start, end)
    frames: dict[str, pd.DataFrame] = {}
    for index, symbol in enumerate(sorted(symbols)):
        rng = np.random.default_rng(seed + index * 17)
        drift = 0.0002 + (index % 5) * 0.00006
        vol = 0.009 + (index % 4) * 0.003
        returns = rng.normal(drift, vol, len(dates))
        close = 100.0 * np.exp(np.cumsum(returns))
        frames[symbol] = pd.DataFrame({
            "Date": dates,
            "Open": close * (1.0 + rng.normal(0.0, 0.002, len(dates))),
            "High": close * (1.0 + np.abs(rng.normal(0.0, 0.006, len(dates)))),
            "Low": close * (1.0 - np.abs(rng.normal(0.0, 0.006, len(dates)))),
            "Close": close,
            "Volume": rng.integers(1_000_000, 5_000_000, len(dates)).astype(float),
        })
    return frames


def market_daily(
    symbols: list[str], as_of: str, years: int
) -> tuple[dict[str, pd.DataFrame], list[tuple[str, str]]]:
    """从现有数据层取日线 OHLCV；单个标的失败不中止。"""
    start = pd.Timestamp(as_of) - pd.DateOffset(years=years + 1)
    frames: dict[str, pd.DataFrame] = {}
    failures: list[tuple[str, str]] = []
    for symbol in symbols:
        try:
            frame = engine_adapter.load_ohlcv(symbol, as_of_date=as_of).copy()
            frame["Date"] = pd.to_datetime(frame["Date"])
            frame = frame[(frame["Date"] >= start) & (frame["Date"] <= pd.Timestamp(as_of))]
            if frame.empty:
                raise ValueError("no rows in window")
            frames[symbol] = frame[["Date", "Open", "High", "Low", "Close", "Volume"]]
        except Exception as exc:  # 单标的失败只记录，交给调用方决定
            failures.append((symbol, f"{type(exc).__name__}: {exc}"))
    return frames, failures


def weekly_close(daily: dict[str, pd.DataFrame]) -> dict[str, pd.Series]:
    """与引擎适配器一致：周收盘序列，标签为该周最后一个交易日。"""
    return {
        symbol: engine_adapter._daily_to_weekly(
            frame.set_index("Date")["Close"].sort_index()
        )
        for symbol, frame in daily.items()
    }


def weekly_ohlcv(daily: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """周线 OHLCV，标签同样取该周最后一个交易日（美东 16:00）。"""
    weekly: dict[str, pd.DataFrame] = {}
    for symbol, frame in daily.items():
        frame = frame.copy()
        frame["Date"] = pd.to_datetime(frame["Date"])
        frame = frame.sort_values("Date")
        frame["_week"] = frame["Date"].dt.to_period("W-FRI")
        aggregated = (
            frame.groupby("_week")
            .agg({
                "Date": "last",
                "Open": "first",
                "High": "max",
                "Low": "min",
                "Close": "last",
                "Volume": "sum",
            })
            .reset_index(drop=True)
            .rename(columns={"Date": "date"})
        )
        aggregated["date"] = (
            pd.to_datetime(aggregated["date"]).dt.tz_localize(TZ).dt.normalize()
            + pd.Timedelta(hours=16)
        )
        weekly[symbol] = aggregated
    return weekly


# ---------------------------------------------------------------------------
# 权重计划
# ---------------------------------------------------------------------------


def build_weight_schedule(
    rotation: dict,
    closes: dict[str, pd.Series],
    work_dir: Path,
    history_years: int,
) -> tuple[dict[pd.Timestamp, dict[str, float]], list[pd.Timestamp], list[str]]:
    """逐周运行包内引擎，得到 {周日期: 目标权重}。"""
    cfg = engine_adapter.resolve_quant_factor_config({
        "cache_dir": str(work_dir),
        "history_years": history_years,
    })
    symbols, _ = engine_adapter.rotation_universe(rotation)
    required = set(engine_adapter.required_market_symbols(rotation))
    missing_required = sorted(required - set(closes))
    if missing_required:
        raise SystemExit(f"缺少市场状态必需标的的行情：{missing_required}")

    available = {symbol: closes[symbol] for symbol in symbols if symbol in closes}
    aligned = engine_adapter.align_weekly(available)
    dates = sorted(set().union(*(set(series.index) for series in aligned.values())))
    engine_cls = engine_adapter.import_engine_class(cfg)
    config_path = engine_adapter.isolated_config_path(rotation, work_dir)

    schedule: dict[pd.Timestamp, dict[str, float]] = {}
    skipped: list[str] = []
    for index, as_of in enumerate(dates):
        if index < WARMUP_WEEKS or index >= len(dates) - 1:
            continue
        price_data = {symbol: series.loc[:as_of] for symbol, series in aligned.items()}
        try:
            weights, _audit = engine_cls(config_path=str(config_path)).run(
                price_data=price_data,
                as_of_date=pd.Timestamp(as_of).strftime("%Y-%m-%d"),
                mode="backtest",
            )
        except Exception as exc:
            skipped.append(f"{pd.Timestamp(as_of).date()}: {type(exc).__name__}: {exc}")
            continue
        target = {
            symbol: float(weight)
            for symbol, weight in weights.weights.items()
            if float(weight) > 1e-9
        }
        schedule[pd.Timestamp(as_of).normalize()] = target
    return schedule, dates, skipped


# ---------------------------------------------------------------------------
# 两种回放
# ---------------------------------------------------------------------------


def internal_replay(
    closes: dict[str, pd.Series],
    schedule: dict[pd.Timestamp, dict[str, float]],
) -> pd.Series:
    """现有 curve_cache 的口径：每周按目标权重持有到下一周，现金收益 0。"""
    dates = sorted(schedule)
    all_dates = sorted(set().union(*(set(series.index) for series in closes.values())))
    curve_dates = [day for day in all_dates if day >= dates[0]]
    equity = [1.0]
    for index in range(len(curve_dates) - 1):
        weights = schedule.get(pd.Timestamp(curve_dates[index]).normalize(), {})
        period_return = 0.0
        for symbol, weight in weights.items():
            series = closes.get(symbol)
            if series is None:
                continue
            p0 = series.get(curve_dates[index])
            p1 = series.get(curve_dates[index + 1])
            if p0 is None or p1 is None or pd.isna(p0) or pd.isna(p1) or p0 == 0:
                continue
            period_return += weight * (float(p1) / float(p0) - 1.0)
        equity.append(equity[-1] * (1.0 + period_return))
    return pd.Series(equity, index=pd.DatetimeIndex(curve_dates))


def akquant_backtest(
    weekly: dict[str, pd.DataFrame],
    schedule: dict[pd.Timestamp, dict[str, float]],
    initial_cash: float,
    commission_rate: float = 0.0,
    slippage: float = 0.0,
):
    """用同一套权重在 AKQuant 里做周度调仓回测。"""
    from akquant import BacktestConfig, Strategy, StrategyConfig, run_backtest
    from akquant.backtest.fill_mode import CurrentClose

    class WeightScheduleStrategy(Strategy):
        def __init__(self) -> None:
            super().__init__()
            self.rebalance_count = 0

        def on_cross_section(self, trading_date, timestamp) -> None:
            key = pd.Timestamp(trading_date).normalize()
            weights = schedule.get(key)
            if not weights:
                return
            total = sum(weights.values())
            if total > 1.0 + 1e-9:
                weights = {symbol: weight / total for symbol, weight in weights.items()}
            self.rebalance_weights(
                weights,
                liquidate_unmentioned=True,
                rebalance_tolerance=1e-10,
            )
            self.rebalance_count += 1

    strategy = WeightScheduleStrategy()
    result = run_backtest(
        data=weekly,
        strategy=strategy,
        symbols=list(weekly),
        initial_cash=initial_cash,
        start_time=str(min(schedule).date()),
        fill_policy=CurrentClose(),
        lot_size=1,
        t_plus_one=False,
        config=BacktestConfig(
            strategy_config=StrategyConfig(
                initial_cash=initial_cash,
                commission_rate=commission_rate,
                slippage={"type": "percent", "value": slippage} if slippage else None,
                enable_fractional_shares=True,
                exit_on_last_bar=False,
                volume_limit_pct=1.0,
            ),
            timezone=TZ,
            days_per_year=BARS_PER_YEAR,
            risk_free_rate=0.0,
            show_progress=False,
        ),
    )
    return result


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------


def summarize(equity: pd.Series) -> dict[str, float | int | str | None]:
    values = equity.astype(float)
    values = values[values > 0]
    if len(values) < 2:
        raise ValueError("权益曲线太短，无法计算指标")
    total = values.iloc[-1] / values.iloc[0] - 1.0
    span_days = (values.index[-1] - values.index[0]).total_seconds() / 86400.0
    annualized = (1.0 + total) ** (365.25 / span_days) - 1.0 if span_days > 0 else 0.0
    returns = values.pct_change().dropna()
    std = float(returns.std(ddof=1)) if len(returns) > 1 else 0.0
    sharpe = (
        float(returns.mean() / std * math.sqrt(BARS_PER_YEAR)) if std > 0 else 0.0
    )
    nav = values / values.iloc[0]
    drawdown = nav / nav.cummax() - 1.0

    def trailing(weeks: int) -> float | None:
        if len(nav) <= weeks:
            return None
        return float(nav.iloc[-1] / nav.iloc[-1 - weeks] - 1.0)

    return {
        "total_return": float(total),
        "annualized_return": float(annualized),
        "ret_4w": trailing(4),
        "ret_12w": trailing(12),
        "ret_26w": trailing(26),
        "sharpe": sharpe,
        "max_drawdown": float(drawdown.min()),
        "current_drawdown": float(drawdown.iloc[-1]),
        "weeks": len(values) - 1,
        "window_start": str(values.index[0].date()),
        "window_end": str(values.index[-1].date()),
    }


def _pct(value) -> str:
    return "n/a" if value is None else f"{value * 100:.2f}%"


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["synthetic", "market"], default="synthetic")
    parser.add_argument("--years", type=int, default=2, help="回放窗口年数（默认 2）")
    parser.add_argument("--as-of", default=date.today().isoformat())
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument(
        "--cost-sensitivity",
        action="store_true",
        help="在同一套权重上跑多组佣金/滑点场景",
    )
    args = parser.parse_args()

    as_of = pd.Timestamp(args.as_of)
    with tempfile.TemporaryDirectory(prefix="akquant_poc_") as tmp:
        work_dir = Path(tmp)
        cfg = engine_adapter.resolve_quant_factor_config({
            "cache_dir": str(work_dir),
            "history_years": args.years,
        })
        rotation = engine_adapter.load_rotation_yaml(cfg)
        market_symbols, _ = engine_adapter.rotation_universe(rotation)
        fallback = (
            (rotation.get("portfolio") or {}).get("fallback") or {}
        ).get("symbols") or []
        trade_symbols = sorted(
            {
                symbol
                for group in (rotation.get("asset_groups") or {}).values()
                for symbol in (group.get("symbols") or [])
            }
            | set(fallback)
        )
        all_symbols = sorted(set(market_symbols) | set(trade_symbols))

        print(f"POC 模式：{args.source}｜分析日：{args.as_of}｜窗口：{args.years} 年")
        print(f"引擎宇宙：{len(market_symbols)} 个；可交易：{len(trade_symbols)} 个")

        if args.source == "synthetic":
            daily = synthetic_daily(
                all_symbols,
                as_of - pd.DateOffset(years=args.years + 1),
                as_of,
                args.seed,
            )
            failures: list[tuple[str, str]] = []
        else:
            print("正在从数据层加载行情（Yahoo，可能受限于网络/限流）…")
            daily, failures = market_daily(all_symbols, args.as_of, args.years)

        if failures:
            print(f"行情缺失 {len(failures)} 个标的：")
            for symbol, reason in failures:
                print(f"  - {symbol}: {reason}")

        closes = weekly_close(daily)
        missing_required = sorted(
            set(engine_adapter.required_market_symbols(rotation)) - set(closes)
        )
        if missing_required:
            raise SystemExit(
                f"缺少必需标的行情，无法生成权重：{missing_required}。"
                " 可改用 --source synthetic 验证机制。"
            )

        print("逐周运行包内引擎生成权重表…")
        schedule, _, skipped = build_weight_schedule(
            rotation, closes, work_dir, args.years
        )
        print(f"权重计划：{len(schedule)} 个调仓周")
        if skipped:
            print(f"引擎跳过 {len(skipped)} 周（示例 {skipped[:3]}）")

        weekly = weekly_ohlcv(daily)
        backtest_universe = {symbol: frame for symbol, frame in weekly.items() if symbol in trade_symbols}
        missing_prices = sorted(set(trade_symbols) - set(backtest_universe))
        if missing_prices:
            print(f"可交易标的缺少行情（权重将按现金处理）：{missing_prices}")

        schedule, dropped = restrict_schedule(schedule, set(backtest_universe))
        if dropped:
            print(f"权重里缺行情的标的已按现金处理：{dropped}")

        replay_closes = {s: closes[s] for s in backtest_universe if s in closes}
        internal_curve = internal_replay(replay_closes, schedule)
        internal_metrics = summarize(internal_curve)

        recent_dates = sorted(schedule)[-4:]
        print("\n最近 4 个调仓周权重：")
        for day in recent_dates:
            weights = schedule[day]
            shown = ", ".join(f"{s}={w:.1%}" for s, w in sorted(weights.items()))
            print(f"  {day.date()}: {shown or '空仓'}")

        print("运行 AKQuant 回测（零成本）…")
        result = akquant_backtest(
            backtest_universe,
            schedule,
            initial_cash=1_000_000.0,
        )
        equity = result.equity_curve
        first_schedule = min(schedule)
        if not equity.empty:
            equity = equity[
                equity.index.tz_localize(None).normalize() >= first_schedule
            ]
        ak_metrics = summarize(equity)

        orders = result.orders_df
        rejected = orders[orders["status"].astype(str).str.lower() == "rejected"] if not orders.empty else orders
        print(f"\nAKQuant 成交：{len(result.trades_df)} 笔；拒单：{len(rejected)} 笔")
        if not rejected.empty:
            columns = [c for c in ("symbol", "side", "quantity", "reject_reason") if c in rejected.columns]
            print(rejected[columns].head(5).to_string(index=False))

        rows = [
            ("总收益", "total_return"),
            ("年化收益", "annualized_return"),
            ("近 4 周", "ret_4w"),
            ("近 12 周", "ret_12w"),
            ("近 26 周", "ret_26w"),
            ("Sharpe（周频年化）", "sharpe"),
            ("最大回撤", "max_drawdown"),
            ("当前回撤", "current_drawdown"),
        ]
        print("\n指标对比（零成本）")
        print(f"{'指标':<18}{'内部回放':>12}{'AKQuant':>12}{'差异':>12}")
        for label, key in rows:
            left = internal_metrics[key]
            right = ak_metrics[key]
            if left is None or right is None:
                diff = "n/a"
            elif key in ("total_return", "annualized_return", "ret_4w", "ret_12w", "ret_26w", "max_drawdown", "current_drawdown"):
                diff = _pct(right - left)
            else:
                diff = f"{right - left:+.4f}"
            left_text = _pct(left) if key != "sharpe" else f"{left:.4f}"
            right_text = _pct(right) if key != "sharpe" else f"{right:.4f}"
            print(f"{label:<18}{left_text:>12}{right_text:>12}{diff:>12}")

        print("\nAKQuant 原始指标：")
        print(f"  total_return_pct={result.metrics.total_return_pct:.4f}")
        print(f"  annualized_return_pct={result.metrics.annualized_return:.4f}")
        print(f"  sharpe_ratio={result.metrics.sharpe_ratio:.6f}")
        print(f"  max_drawdown_pct={result.metrics.max_drawdown_pct:.4f}")

        cost_results: list[dict] = []
        if args.cost_sensitivity:
            scenarios = [
                ("零成本", 0.0, 0.0),
                ("佣金 3bp", 0.0003, 0.0),
                ("佣金 3bp + 滑点 1bp", 0.0003, 0.0001),
                ("佣金 5bp + 滑点 2bp", 0.0005, 0.0002),
            ]
            print("\n成本敏感性（AKQuant，同一套权重）")
            print(
                f"{'场景':<22}{'总收益':>10}{'年化':>10}{'Sharpe':>10}"
                f"{'最大回撤':>10}{'成交':>8}{'拒单':>8}"
            )
            for name, commission, slip in scenarios:
                scenario = akquant_backtest(
                    backtest_universe,
                    schedule,
                    initial_cash=1_000_000.0,
                    commission_rate=commission,
                    slippage=slip,
                )
                scenario_equity = scenario.equity_curve
                if not scenario_equity.empty:
                    scenario_equity = scenario_equity[
                        scenario_equity.index.tz_localize(None).normalize() >= first_schedule
                    ]
                metrics = summarize(scenario_equity)
                scenario_orders = scenario.orders_df
                scenario_rejected = (
                    int((scenario_orders["status"].astype(str).str.lower() == "rejected").sum())
                    if not scenario_orders.empty
                    else 0
                )
                print(
                    f"{name:<22}{_pct(metrics['total_return']):>10}"
                    f"{_pct(metrics['annualized_return']):>10}{metrics['sharpe']:>10.4f}"
                    f"{_pct(metrics['max_drawdown']):>10}{len(scenario.trades_df):>8}"
                    f"{scenario_rejected:>8}"
                )
                cost_results.append({
                    "scenario": name,
                    "commission_rate": commission,
                    "slippage": slip,
                    "metrics": metrics,
                    "trades": len(scenario.trades_df),
                    "rejected": scenario_rejected,
                })

        if args.json:
            payload = {
                "source": args.source,
                "as_of": args.as_of,
                "years": args.years,
                "schedule_weeks": len(schedule),
                "internal": internal_metrics,
                "akquant": ak_metrics,
                "akquant_raw": {
                    "total_return_pct": result.metrics.total_return_pct,
                    "annualized_return_pct": result.metrics.annualized_return,
                    "sharpe_ratio": result.metrics.sharpe_ratio,
                    "max_drawdown_pct": result.metrics.max_drawdown_pct,
                },
                "trades": len(result.trades_df),
                "rejected": len(rejected),
                "cost_sensitivity": cost_results,
            }
            args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"\n结果已写入 {args.json}")


if __name__ == "__main__":
    main()
