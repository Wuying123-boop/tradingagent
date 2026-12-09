"""The run engine, with the graph swapped for a scripted fake.

The engine is the part that turns the graph's stream into the window's events and
the run's files; these tests drive it without a model, a key or a network.
"""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

import desktop.engine as engine
from desktop.run_settings import RunSettings

TODAY = datetime.date.today().isoformat()


class _Message:
    """Stands in for a LangChain message: content, an id and tool calls."""

    def __init__(self, content: str, tool_calls=None):
        self.id = f"m-{content}"
        self.content = content
        self.tool_calls = tool_calls or []


class _Propagator:
    def get_graph_args(self, callbacks=None):
        return {"stream_mode": "values", "config": {"callbacks": callbacks or []}}


class _FakeGraph:
    """A graph that yields a fixed stream and records the calls made on it."""

    instances: list = []

    def __init__(self, analysts, config=None, debug=False, callbacks=None):
        self.analysts = tuple(analysts)
        self.config = config or {}
        self.selected_analysts = self.analysts
        self.propagator = _Propagator()
        self._resuming = False
        self.recorded = 0
        self.cleared = 0
        self.ended = 0
        self.saved = None
        _FakeGraph.instances.append(self)

    def run_settings(self):
        return {
            "version": "test", "llm_provider": "openai",
            "deep_think_llm": "d", "quick_think_llm": "q",
            "analysts": list(self.analysts),
            "max_debate_rounds": 1, "max_risk_discuss_rounds": 1,
            "output_language": "Chinese", "data_vendors": {}, "tool_vendors": {},
        }

    def create_run_state(self, *args, **kwargs):
        return {"messages": []}

    def begin_checkpoint(self, *args, **kwargs):
        return None

    def checkpoint_input(self, state):
        return state

    def default_report_path(self, ticker):
        return Path(self.config["results_dir"]) / "reports" / f"{ticker}_stamp"

    def save_reports(self, state, ticker, save_path=None, html=True):
        self.saved = (Path(save_path), html)
        Path(save_path).mkdir(parents=True, exist_ok=True)
        (Path(save_path) / "complete_report.md").write_text("report", encoding="utf-8")
        return Path(save_path) / "complete_report.md"

    def record_decision(self, *args):
        self.recorded += 1

    def clear_checkpoint_on_success(self, *args):
        self.cleared += 1

    def end_checkpoint(self):
        self.ended += 1

    def stream_run(self, graph_input, **args):
        yield (
            [_Message("正在分析", [{"name": "get_stock_data", "args": {"ticker": "NVDA"}}])],
            {"market_report": "## 市场\n上涨", "messages": []},
        )
        yield (
            [],
            {
                "investment_debate_state": {"bull_history": "看多", "bear_history": "看空"},
                "investment_plan": "研究结论",
            },
        )
        yield [], {"trader_investment_plan": "交易计划"}
        yield (
            [],
            {
                "risk_debate_state": {
                    "aggressive_history": "激进", "conservative_history": "保守",
                    "neutral_history": "中性",
                },
                "final_trade_decision": "Rating: Buy\n买入并持有",
            },
        )


class _StopGraph(_FakeGraph):
    """Stops the run from inside the stream, the way a user's click does."""

    def stream_run(self, graph_input, **args):
        self.stop_after = {"value": False}
        yield [], {"market_report": "## 市场"}
        self.stop_after["value"] = True
        yield [], {"final_trade_decision": "Rating: Buy"}


class _BoomGraph(_FakeGraph):
    def __init__(self, *args, **kwargs):
        raise ValueError("boom")


def _settings(tmp_path: Path, **overrides) -> RunSettings:
    values = {
        "ticker": "NVDA",
        "trade_date": TODAY,
        "analysts": ["market"],
        "llm_provider": "openai",
        "quick_think_llm": "q",
        "deep_think_llm": "d",
        "output_language": "Chinese",
        "research_depth": 1,
        "save_report": True,
        "html_report": True,
        "advanced": {"results_dir": str(tmp_path)},
    }
    values.update(overrides)
    return RunSettings(**values)


def _collect(events: list):
    def emit(kind: str, payload) -> None:
        events.append((kind, payload))

    return emit


@pytest.mark.unit
def test_a_run_reports_its_events_and_saves_the_report(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(engine, "TradingAgentsGraph", _FakeGraph)
    _FakeGraph.instances.clear()
    events: list = []

    outcome = engine.run_analysis(_settings(tmp_path), _collect(events))

    assert outcome.ok is True
    assert outcome.error == ""
    assert outcome.rating == "Buy"
    kinds = [kind for kind, _payload in events]
    for expected in ("plan", "message", "tool", "agent", "section", "stats", "report"):
        assert expected in kinds, expected
    graph = _FakeGraph.instances[0]
    assert (graph.recorded, graph.cleared, graph.ended) == (1, 1, 1)
    assert graph.saved is not None and graph.saved[1] is True
    assert outcome.report_dir.endswith("NVDA_stamp")
    assert outcome.html_path.endswith("complete_report.html")
    assert outcome.state["market_report"] == "## 市场\n上涨"
    assert Path(outcome.run_dir) == (tmp_path / "NVDA" / TODAY).resolve()


@pytest.mark.unit
def test_the_plan_lists_the_teams_this_run_has(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(engine, "TradingAgentsGraph", _FakeGraph)
    _FakeGraph.instances.clear()
    events: list = []

    engine.run_analysis(_settings(tmp_path, analysts=["market", "news"]), _collect(events))

    plan = next(payload for kind, payload in events if kind == "plan")
    agents = [agent for _title, members in plan["teams"] for agent in members]
    assert "Market Analyst" in agents
    assert "News Analyst" in agents
    assert "Fundamentals Analyst" not in agents
    assert set(plan["sections"]) >= {"market_report", "investment_plan", "final_trade_decision"}


@pytest.mark.unit
def test_cancelling_stops_without_recording_a_decision(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(engine, "TradingAgentsGraph", _StopGraph)
    _FakeGraph.instances.clear()

    def should_stop() -> bool:
        graph = _FakeGraph.instances[0]
        return getattr(graph, "stop_after", {}).get("value", False)

    outcome = engine.run_analysis(_settings(tmp_path), _collect([]), should_stop)

    assert outcome.cancelled is True
    assert outcome.ok is False
    graph = _FakeGraph.instances[0]
    assert graph.recorded == 0
    assert graph.ended == 1


@pytest.mark.unit
def test_a_failed_run_is_reported_not_raised(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(engine, "TradingAgentsGraph", _BoomGraph)
    events: list = []

    outcome = engine.run_analysis(_settings(tmp_path), _collect(events))

    assert outcome.ok is False
    assert outcome.error == "boom"
    assert any(kind == "error" for kind, _payload in events)
    assert "ValueError" in outcome.traceback_text


@pytest.mark.unit
def test_an_invalid_form_is_refused_before_the_graph_is_built(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(engine, "TradingAgentsGraph", _FakeGraph)
    _FakeGraph.instances.clear()

    outcome = engine.run_analysis(_settings(tmp_path, ticker="bad ticker!"), _collect([]))

    assert outcome.ok is False
    assert "标的" in outcome.error
    assert _FakeGraph.instances == []


@pytest.mark.unit
def test_the_run_writes_the_same_trail_as_the_cli(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(engine, "TradingAgentsGraph", _FakeGraph)
    _FakeGraph.instances.clear()

    outcome = engine.run_analysis(_settings(tmp_path), _collect([]))

    run_dir = tmp_path / "NVDA" / TODAY
    assert Path(outcome.run_dir) == run_dir.resolve()
    log_text = (run_dir / "message_tool.log").read_text(encoding="utf-8")
    assert "正在分析" in log_text
    assert "[Tool Call] get_stock_data" in log_text
    assert (run_dir / "reports" / "market_report.md").is_file()
