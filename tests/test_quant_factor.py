"""Tests for the Quant Factor Analyst (Adaptive Rotation integration)."""

import numpy as np
import pandas as pd
import pytest

from tradingagents.agents.state import AgentState
from tradingagents.graph.analyst_execution import build_analyst_execution_plan
from tradingagents.quant_factor import backtest as quant_backtest, engine_adapter
from tradingagents.quant_factor.schemas import (
    CurveStats,
    QuantFactorResult,
    render_factor_report,
)

TRADE_DATE = "2024-06-14"  # a Friday


def test_analyst_registration():
    plan = build_analyst_execution_plan(["quant"])
    assert len(plan.specs) == 1
    spec = plan.specs[0]
    assert spec.key == "quant"
    assert spec.agent_node == "Quant Factor Analyst"
    assert spec.report_key == "quant_factor_report"
    # 和工具型分析师一样，它通过工具子图取得证据。
    assert [tool.name for tool in spec.tools] == ["get_quant_factor_report"]


def _result() -> QuantFactorResult:
    return QuantFactorResult(
        ticker="AAPL",
        trade_date=TRADE_DATE,
        in_universe=True,
        target_weight=0.123,
        asset_group="group_a_growth_tech",
        group_active=True,
        group_rank=1,
        group_count=3,
        group_excess_return=0.045,
        zscore=1.83,
        rank_in_group=2,
        group_size=7,
        regime_state="neutral",
        group_cap=0.70,
        cash_floor=0.10,
        cash_weight=0.15,
        invested_weight=0.85,
        exception_asset=False,
    )


def test_quant_tool_returns_the_deterministic_evidence(monkeypatch):
    """模型通过工具取证据，而不是在提示里收到预先算好的数字。"""
    from tradingagents.agents.tools import get_quant_factor_report

    seen = {}

    def fake_compute(ticker, trade_date, cfg):
        seen["call"] = (ticker, trade_date)
        return _result()

    monkeypatch.setattr("tradingagents.quant_factor.compute_quant_factor", fake_compute)
    monkeypatch.setattr(
        "tradingagents.quant_factor.get_strategy_curve_stats", lambda *args: None
    )

    text = get_quant_factor_report.func("AAPL", TRADE_DATE)
    assert seen["call"] == ("AAPL", TRADE_DATE)
    assert "Quant factor snapshot" in text
    assert "group_a_growth_tech" in text
    assert "12.3%" in text
    assert "Strategy curve" in text


def test_quant_tool_degrades_to_a_missing_marker(monkeypatch):
    """因子计算失败时工具返回缺失说明，而不是终止整次运行。"""
    from tradingagents.agents.tools import get_quant_factor_report

    def boom(*args):
        raise engine_adapter.QuantFactorError("rotation config missing")

    monkeypatch.setattr("tradingagents.quant_factor.compute_quant_factor", boom)
    text = get_quant_factor_report.func("AAPL", TRADE_DATE)
    assert "没有量化因子报告" in text
    assert "rotation config missing" in text


def test_state_field():
    assert "quant_factor_report" in AgentState.__annotations__


def test_render_factor_report():
    result = QuantFactorResult(
        ticker="AAPL",
        trade_date=TRADE_DATE,
        in_universe=True,
        target_weight=0.123,
        asset_group="group_a_growth_tech",
        group_active=True,
        group_rank=1,
        group_count=3,
        group_excess_return=0.045,
        zscore=1.83,
        rank_in_group=2,
        group_size=7,
        regime_state="neutral",
        group_cap=0.70,
        cash_floor=0.10,
        cash_weight=0.15,
        invested_weight=0.85,
        exception_asset=False,
    )
    stats = CurveStats(
        as_of_date=TRADE_DATE,
        window_start="2021-06-14",
        weeks=156,
        ret_4w=0.021,
        ret_12w=0.058,
        ret_26w=0.112,
        sharpe_annualized=1.24,
        max_drawdown=-0.18,
        current_drawdown=-0.05,
    )
    md = render_factor_report(result, stats, "AAPL", TRADE_DATE)
    # Position / weight
    assert "12.3%" in md
    assert "group_a_growth_tech" in md
    # Group strength ranking
    assert "#1 of 3" in md
    assert "4.5%" in md
    # Intra-group Z-score ranking
    assert "1.83" in md
    assert "rank 2 of 7" in md
    # Regime and risk constraints
    assert "neutral" in md
    assert "70.0%" in md  # group cap
    assert "10.0%" in md  # cash floor
    # Curve statistics
    assert "5.8%" in md   # 12-week return
    assert "Sharpe" in md
    assert "1.24" in md
    assert "18.0%" in md  # max drawdown
    # Provenance / caveats
    assert "yfinance" in md
    assert "weekly" in md.lower()


def test_engine_and_rotation_config_ship_with_the_package():
    """量化因子的引擎与默认策略 YAML 都在本包内，不依赖外部检出目录。"""
    cfg = engine_adapter.resolve_quant_factor_config(None)
    rotation = engine_adapter.load_rotation_yaml(cfg)
    assert rotation["asset_groups"]

    config_path = engine_adapter.rotation_config_path(cfg)
    assert config_path.is_file()
    assert config_path.name == "rotation_config.yaml"

    engine_cls = engine_adapter.import_engine_class(cfg)
    assert engine_cls.__module__.startswith("tradingagents.quant_factor.engine")


def test_custom_rotation_config_path_is_honoured(tmp_path):
    custom = tmp_path / "custom.yaml"
    custom.write_text(
        "asset_groups:\n  group_a:\n    symbols: [AAA]\n    group_cap: 0.5\n",
        encoding="utf-8",
    )
    cfg = {"finrl_rotation_config": str(custom)}
    rotation = engine_adapter.load_rotation_yaml(cfg)
    assert list(rotation["asset_groups"]) == ["group_a"]
    assert engine_adapter.rotation_config_path(cfg) == custom


def test_missing_rotation_config_reports_the_path(tmp_path):
    missing = tmp_path / "missing.yaml"
    with pytest.raises(engine_adapter.QuantFactorError, match="rotation config not found"):
        engine_adapter.load_rotation_yaml({"finrl_rotation_config": str(missing)})


def _fake_ohlcv(symbol: str, as_of_date: str) -> pd.DataFrame:
    """Deterministic random-walk OHLCV; deliberately extends past as_of_date so
    the test proves the adapter — not the vendor — truncates at the trade date."""
    seed = abs(hash(("quant-factor-test", symbol))) % (2**32)
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end="2025-01-31", periods=800)
    drift = 0.0004 + (seed % 7) * 0.0001
    returns = rng.normal(drift, 0.015, size=len(dates))
    close = 100.0 * np.exp(np.cumsum(returns))
    return pd.DataFrame(
        {
            "Date": dates,
            "Open": close,
            "High": close * 1.01,
            "Low": close * 0.99,
            "Close": close,
            "Volume": 1_000_000,
        }
    )


def test_price_fetch_falls_back_to_the_configured_vendor_chain(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("yahoo unavailable")

    csv = (
        "# Stock data for NVDA\n"
        "Date,Open,High,Low,Close,Volume\n"
        "2024-06-03,1,1,1,1,100\n"
        "2024-06-10,1,1,1,1,100\n"
    )
    monkeypatch.setattr(engine_adapter, "load_ohlcv", boom)
    monkeypatch.setattr(engine_adapter, "route_to_vendor", lambda *args: csv)

    weekly = engine_adapter.fetch_weekly_price_data(["NVDA"], TRADE_DATE, history_years=1)
    assert "NVDA" in weekly
    assert len(weekly["NVDA"]) == 2


def test_engine_adapter_alignment(monkeypatch, tmp_path):
    """The price_data fed to the bundled engine must end at or before the trade date."""
    cfg = {
        "history_years": 3,
        "cache_dir": str(tmp_path),
        "compute_timeout_seconds": 120,
    }
    engine_cls = engine_adapter.import_engine_class(cfg)

    monkeypatch.setattr(engine_adapter, "load_ohlcv", _fake_ohlcv)

    captured = {}
    original_run = engine_cls.run

    def spy(self, price_data, as_of_date, **kwargs):
        captured["price_data"] = price_data
        captured["as_of_date"] = as_of_date
        return original_run(self, price_data, as_of_date, **kwargs)

    monkeypatch.setattr(engine_cls, "run", spy)

    result = engine_adapter.compute_quant_factor("NVDA", TRADE_DATE, cfg)

    assert captured, "the engine was never called"
    trade_ts = pd.Timestamp(TRADE_DATE)
    assert captured["price_data"], "price_data was empty"
    for symbol, series in captured["price_data"].items():
        assert series.dropna().index.max() <= trade_ts, (
            f"{symbol} carries a row past the trade date"
        )
    # NVDA sits in the rotation universe's growth-tech group.
    assert result.in_universe
    assert result.asset_group is not None
    assert 0.0 <= result.target_weight <= 1.0
    assert result.group_count >= 2

    # The rewritten config redirects every output path into the TA cache dir.
    rewritten = tmp_path / "adaptive_rotation_ta.yaml"
    assert rewritten.exists()
    text = rewritten.read_text(encoding="utf-8")
    assert str(tmp_path) in text


def test_rotation_universe_covers_fallback_symbols():
    cfg = engine_adapter.resolve_quant_factor_config(None)
    rotation = engine_adapter.load_rotation_yaml(cfg)
    symbols, mapping = engine_adapter.rotation_universe(rotation)
    tradeable = engine_adapter.tradeable_symbols(rotation)
    fallback = engine_adapter.fallback_symbols(rotation)

    assert "SPY" in fallback
    assert "SPY" not in mapping
    assert set(tradeable) <= set(symbols)
    assert "SPY" in symbols


def test_weekly_ohlcv_is_aggregated_from_daily(monkeypatch):
    monkeypatch.setattr(engine_adapter, "load_ohlcv", _fake_ohlcv)
    weekly = engine_adapter.fetch_weekly_ohlcv(["NVDA"], TRADE_DATE, history_years=1)
    frame = weekly["NVDA"]
    assert list(frame.columns) == ["Date", "Open", "High", "Low", "Close", "Volume"]
    assert len(frame) > 30
    assert frame["Date"].max() <= pd.Timestamp(TRADE_DATE)
    assert (frame["High"] >= frame[["Open", "Close"]].max(axis=1)).all()
    assert (frame["Low"] <= frame[["Open", "Close"]].min(axis=1)).all()


def test_internal_curve_stats_matches_weekly_returns():
    dates = pd.date_range(end=TRADE_DATE, periods=30, freq="W-FRI")
    first = pd.Series(np.linspace(100.0, 130.0, len(dates)), index=dates)
    second = pd.Series(np.linspace(50.0, 55.0, len(dates)), index=dates)
    schedule = {day: {"AAA": 0.5, "BBB": 0.3} for day in dates}

    stats = quant_backtest.internal_curve_stats(
        {"AAA": first, "BBB": second}, schedule, TRADE_DATE
    )
    assert stats is not None
    expected = 1.0
    for index in range(len(dates) - 1):
        period = (
            0.5 * (first.iloc[index + 1] / first.iloc[index] - 1.0)
            + 0.3 * (second.iloc[index + 1] / second.iloc[index] - 1.0)
        )
        expected *= 1.0 + period
    assert stats.total_return == pytest.approx(expected - 1.0, rel=1e-9)
    assert stats.engine == "internal"
    assert stats.weeks == len(dates) - 1


def test_restrict_schedule_treats_missing_symbols_as_cash():
    day = pd.Timestamp("2026-01-02")
    restricted, dropped = quant_backtest.restrict_schedule(
        {day: {"AAA": 0.5, "MISSING": 0.2}}, {"AAA"}
    )
    assert restricted[day] == {"AAA": 0.5}
    assert dropped == ["MISSING"]


def test_backtest_engine_resolution_and_fallback(monkeypatch):
    monkeypatch.setattr(quant_backtest, "_akquant_version", lambda: None)
    assert quant_backtest.resolve_backtest_engine({"backtest_engine": "auto"}) == "internal"
    assert quant_backtest.resolve_backtest_engine({"backtest_engine": "akquant"}) == "internal"

    monkeypatch.setattr(quant_backtest, "_akquant_version", lambda: (0, 3, 0))
    assert quant_backtest.resolve_backtest_engine({"backtest_engine": "auto"}) == "internal"

    monkeypatch.setattr(quant_backtest, "_akquant_version", lambda: (0, 4, 20))
    assert quant_backtest.resolve_backtest_engine({"backtest_engine": "auto"}) == "akquant"
    assert quant_backtest.resolve_backtest_engine({"backtest_engine": "internal"}) == "internal"


def test_render_mentions_the_backtest_engine():
    stats = CurveStats(
        as_of_date=TRADE_DATE,
        window_start="2024-01-05",
        weeks=24,
        ret_4w=0.01,
        sharpe_annualized=1.1,
        max_drawdown=-0.1,
        current_drawdown=-0.02,
        engine="akquant 0.4.20",
        total_return=0.12,
        annualized_return=0.08,
        trades=42,
        rejected_orders=1,
    )
    md = render_factor_report(_result(), stats, "AAPL", TRADE_DATE)
    assert "Engine: akquant 0.4.20" in md
    assert "42 trades" in md
    assert "1 rejected orders" in md
    assert "AKQuant event-driven backtest" in md


def test_akquant_curve_matches_internal_replay():
    pytest.importorskip("akquant")
    rng = np.random.default_rng(11)
    dates = pd.date_range(end=TRADE_DATE, periods=30, freq="W-FRI")
    timestamps = dates.tz_localize("America/New_York") + pd.Timedelta(hours=16)
    weekly: dict[str, pd.DataFrame] = {}
    closes: dict[str, pd.Series] = {}
    for symbol in ("AAA", "BBB", "CCC"):
        close = 100.0 * np.exp(np.cumsum(rng.normal(0.001, 0.02, len(dates))))
        weekly[symbol] = pd.DataFrame({
            "date": timestamps,
            "open": close * 1.001,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": 1_000_000.0,
        })
        closes[symbol] = pd.Series(close, index=dates)
    schedule = {pd.Timestamp(day): {"AAA": 0.5, "BBB": 0.3} for day in dates[:-1]}
    cfg = {
        "backtest_engine": "akquant",
        "backtest_initial_cash": 100_000.0,
        "backtest_commission_rate": 0.0,
        "backtest_slippage": 0.0,
        "backtest_timezone": "America/New_York",
        "backtest_days_per_year": 52.0,
    }

    ak_stats = quant_backtest.akquant_curve_stats(weekly, schedule, cfg, TRADE_DATE)
    internal = quant_backtest.internal_curve_stats(closes, schedule, TRADE_DATE)
    assert ak_stats is not None and internal is not None
    assert ak_stats.engine.startswith("akquant")
    assert ak_stats.trades and ak_stats.trades > 0
    assert ak_stats.total_return == pytest.approx(internal.total_return, abs=0.02)
