"""Tests for the Quant Factor Analyst (FinRL Adaptive Rotation integration)."""

import numpy as np
import pandas as pd
import pytest

from tradingagents.agents.state import AgentState
from tradingagents.graph.analyst_execution import build_analyst_execution_plan
from tradingagents.quant_factor import engine_adapter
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
    assert spec.tools == ()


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


def test_engine_adapter_alignment(monkeypatch, tmp_path):
    """The price_data fed to the FinRL engine must end at or before the trade date."""
    cfg = {
        "finrl_project_path": "D:/pyfile/FinRL-Trading",
        "finrl_rotation_config": "src/strategies/AdaptiveRotationConf_v1.2.1.yaml",
        "history_years": 3,
        "cache_dir": str(tmp_path),
        "compute_timeout_seconds": 120,
    }
    try:
        engine_cls = engine_adapter.import_engine_class(cfg)
    except engine_adapter.QuantFactorError as exc:
        pytest.skip(f"FinRL engine not importable: {exc}")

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
