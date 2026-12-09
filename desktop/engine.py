"""在窗口之外执行一次分析，并报告发生的一切。

``run_analysis`` 是纯 Python：它接收运行设置、``emit`` 回调与 ``should_stop``
判断，把运行流式送入它们。``desktop.runner`` 中的 Qt 包装把那些事件转成
信号，因此引擎本身可以在测试中运行，无需窗口（也无需安装 Qt）。

事件为 ``(kind, payload)``：

``plan``     本次运行拥有的团队与报告分节（开始时一次）
``message``  agent 或系统消息：``{time, type, content}``
``tool``     一次工具调用：``{time, name, args}``
``agent``    agent 状态变化：``{agent, status}``
``section``  写入了报告分节：``{section, content}``
``stats``    计数器与已耗时
``phase``    供窗口状态栏显示的一行文字
``warning``  某处出了问题但运行继续
``error``    运行失败：``{message, traceback}``
``report``   完成的报告页：``{html, rating, review}``
"""

from __future__ import annotations

import logging
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from cli.display import AnalystWallTimeTracker, apply_chunk_updates, classify_message_type
from cli.stats_handler import StatsCallbackHandler
from desktop.report_render import generated_stamp, state_to_html
from desktop.run_settings import RunSettings
from desktop.run_state import new_buffer, section_titles, teams_for
from tradingagents.agents.rating import is_review, run_rating
from tradingagents.dataflows.symbols import safe_ticker_component
from tradingagents.graph.analyst_execution import build_analyst_execution_plan
from tradingagents.graph.trading_graph import TradingAgentsGraph
from tradingagents.portfolio import load_portfolio

log = logging.getLogger(__name__)

Emit = Callable[[str, Any], None]


@dataclass
class RunOutcome:
    """一次运行的产出，按窗口展示它的口径。"""

    ok: bool = False
    cancelled: bool = False
    error: str = ""
    traceback_text: str = ""
    state: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)
    rating: str = ""
    html: str = ""
    run_dir: str = ""
    report_dir: str = ""
    html_path: str = ""
    markdown_path: str = ""
    elapsed: float = 0.0
    ticker: str = ""
    trade_date: str = ""
    resumed: bool = False
    started_at: str = ""


class _RunLog:
    """本次运行的磁盘轨迹，按 CLI 的写法写出。"""

    def __init__(self, config: dict, ticker: str, trade_date: str):
        self.directory = Path(config["results_dir"]) / safe_ticker_component(ticker) / trade_date
        self.directory.mkdir(parents=True, exist_ok=True)
        self.reports = self.directory / "reports"
        self.reports.mkdir(parents=True, exist_ok=True)
        self.log_file = self.directory / "message_tool.log"
        self.log_file.touch(exist_ok=True)

    def message(self, timestamp: str, kind: str, content) -> None:
        text = str(content or "").replace("\n", " ")
        with open(self.log_file, "a", encoding="utf-8") as handle:
            handle.write(f"{timestamp} [{kind}] {text}\n")

    def tool_call(self, timestamp: str, name: str, args) -> None:
        rendered = ", ".join(f"{key}={value}" for key, value in (args or {}).items())
        with open(self.log_file, "a", encoding="utf-8") as handle:
            handle.write(f"{timestamp} [Tool Call] {name}({rendered})\n")

    def section(self, section: str, content) -> None:
        text = "\n".join(str(item) for item in content) if isinstance(content, list) else str(content)
        (self.reports / f"{section}.md").write_text(text, encoding="utf-8")


def _stats_payload(stats: StatsCallbackHandler, buffer, started: float,
                   tracker: AnalystWallTimeTracker) -> dict:
    payload = stats.get_stats()
    payload.update({
        "elapsed": time.monotonic() - started,
        "agents_done": sum(1 for status in buffer.agent_status.values() if status == "completed"),
        "agents_total": len(buffer.agent_status),
        "reports_done": buffer.get_completed_reports_count(),
        "reports_total": len(buffer.report_sections),
        "wall_time": tracker.format_summary(),
    })
    return payload


def _say(buffer, emit: Emit, run_log: _RunLog, text: str) -> None:
    """一条系统行：写入消息日志、窗口与本次运行的文件。"""
    buffer.add_message("System", text)
    timestamp, kind, content = buffer.messages[-1]
    run_log.message(timestamp, kind, content)
    emit("message", {"time": timestamp, "type": kind, "content": content})


def _consume_messages(buffer, messages, emit: Emit, run_log: _RunLog) -> None:
    """取走 agent 的消息与工具调用，每条只取一次（状态会重复给出它们）。"""
    for message in messages:
        message_id = getattr(message, "id", None)
        if message_id is not None:
            if message_id in buffer._processed_message_ids:   # 与 CLI 使用的同一集合
                continue
            buffer._processed_message_ids.add(message_id)
        kind, content = classify_message_type(message)
        if content and content.strip():
            buffer.add_message(kind, content)
            timestamp, stored_kind, stored = buffer.messages[-1]
            run_log.message(timestamp, stored_kind, stored)
            emit("message", {"time": timestamp, "type": stored_kind, "content": stored})
        for tool_call in getattr(message, "tool_calls", None) or []:
            if isinstance(tool_call, dict):
                name, args = tool_call["name"], tool_call["args"]
            else:
                name, args = tool_call.name, tool_call.args
            buffer.add_tool_call(name, args)
            timestamp, stored_name, stored_args = buffer.tool_calls[-1]
            run_log.tool_call(timestamp, stored_name, stored_args)
            emit("tool", {"time": timestamp, "name": stored_name, "args": stored_args})


def _flush_changes(emit: Emit, buffer, run_log: _RunLog,
                   previous_status: dict, previous_sections: dict) -> None:
    """报告自上次刷新以来缓冲中发生变化的内容。"""
    for agent, status in buffer.agent_status.items():
        if previous_status.get(agent) != status:
            previous_status[agent] = status
            emit("agent", {"agent": agent, "status": status})
    for section, content in buffer.report_sections.items():
        if not content or content == previous_sections.get(section):
            continue
        previous_sections[section] = content
        run_log.section(section, content)
        emit("section", {"section": section, "content": content})


def run_analysis(settings: RunSettings, emit: Emit,
                 should_stop: Callable[[], bool] | None = None,
                 env_path: Path | None = None) -> RunOutcome:
    """执行一次分析并发出事件；从不抛异常，返回结果。"""
    stop = should_stop or (lambda: False)
    outcome = RunOutcome(started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    started = time.monotonic()
    graph = None
    try:
        problems = settings.validate(env_path=env_path)
        if problems:
            raise ValueError("；".join(problems))

        config = settings.build_config()
        ticker = settings.canonical_ticker()
        trade_date = settings.trade_date
        asset_type = settings.asset_type()
        outcome.ticker, outcome.trade_date = ticker, trade_date
        emit("phase", f"正在准备 {ticker} · {trade_date} 的分析…")

        portfolio = load_portfolio(settings.portfolio_path) if settings.portfolio_path.strip() else None
        analyst_keys = settings.analyst_keys()
        stats = StatsCallbackHandler()
        graph = TradingAgentsGraph(analyst_keys, config=config, debug=False, callbacks=[stats])
        outcome.settings = graph.run_settings()

        buffer = new_buffer(analyst_keys)
        tracker = AnalystWallTimeTracker(build_analyst_execution_plan(analyst_keys))
        run_log = _RunLog(config, ticker, trade_date)
        outcome.run_dir = str(run_log.directory.resolve())
        emit("plan", {"teams": teams_for(buffer), "sections": section_titles(buffer)})

        _say(buffer, emit, run_log, f"标的：{ticker}" + (f"（{asset_type}）" if asset_type != "stock" else ""))
        _say(buffer, emit, run_log, f"分析日期：{trade_date}")
        _say(buffer, emit, run_log, f"分析师：{', '.join(analyst_keys)}")
        previous_status: dict = {}
        previous_sections: dict = {}
        _flush_changes(emit, buffer, run_log, previous_status, previous_sections)
        emit("stats", _stats_payload(stats, buffer, started, tracker))

        init_state = graph.create_run_state(ticker, trade_date, asset_type, portfolio)
        args = graph.propagator.get_graph_args(callbacks=[stats])
        checkpoint_id = graph.begin_checkpoint(ticker, trade_date, asset_type, portfolio)
        outcome.resumed = bool(getattr(graph, "_resuming", False))
        if checkpoint_id is not None:
            args.setdefault("config", {}).setdefault("configurable", {})["thread_id"] = checkpoint_id
            _say(buffer, emit, run_log,
                 "发现未完成的运行，将从检查点继续。" if outcome.resumed else "已启用检查点。")
        if should_stop is not None and stop():
            outcome.cancelled = True
            emit("phase", "已在开始前停止。")
            return outcome

        emit("phase", "分析进行中…")
        stream = graph.stream_run(graph.checkpoint_input(init_state), **args)
        trace: list[dict] = []
        cancelled = False
        try:
            for messages, chunk in stream:
                if stop():
                    cancelled = True
                    break
                _consume_messages(buffer, messages, emit, run_log)
                if chunk is not None:
                    apply_chunk_updates(buffer, chunk, wall_time_tracker=tracker)
                    trace.append(chunk)
                    _flush_changes(emit, buffer, run_log, previous_status, previous_sections)
                emit("stats", _stats_payload(stats, buffer, started, tracker))
        finally:
            stream.close()

        if cancelled:
            outcome.cancelled = True
            emit("phase", "已停止：本次运行未记录决策，检查点保留以便续跑。")
            return outcome

        final_state: dict = {}
        for chunk in trace:
            final_state.update(chunk)

        graph.record_decision(ticker, trade_date, final_state)
        graph.clear_checkpoint_on_success(ticker, trade_date, asset_type, portfolio)

        for agent in buffer.agent_status:
            buffer.update_agent_status(agent, "completed")
        for section in buffer.report_sections:
            if final_state.get(section):
                buffer.update_report_section(section, final_state[section])
        _flush_changes(emit, buffer, run_log, previous_status, previous_sections)

        outcome.state = final_state
        outcome.rating = run_rating(final_state) if final_state.get("final_trade_decision") else ""
        emit("stats", _stats_payload(stats, buffer, started, tracker))
        emit("phase", "分析完成。")

        if settings.save_report:
            save_path = (Path(settings.save_path).expanduser() if settings.save_path.strip()
                         else graph.default_report_path(ticker))
            try:
                graph.save_reports(final_state, ticker, save_path, html=settings.html_report)
                outcome.report_dir = str(Path(save_path).resolve())
                outcome.markdown_path = str((Path(save_path) / "complete_report.md").resolve())
                if settings.html_report:
                    outcome.html_path = str((Path(save_path) / "complete_report.html").resolve())
                emit("phase", f"报告已保存：{outcome.report_dir}")
            except Exception as exc:   # 磁盘写满也不能丢掉本次运行的结果
                log.exception("saving the report failed")
                emit("warning", f"报告保存失败：{exc}")

        outcome.html = state_to_html(final_state, outcome.settings)
        outcome.ok = True
        emit("report", {
            "html": outcome.html,
            "rating": outcome.rating,
            "review": bool(outcome.rating) and is_review(outcome.rating),
            "generated": generated_stamp(),
        })
        return outcome
    except Exception as exc:
        log.exception("analysis failed")
        message = str(exc) or type(exc).__name__
        outcome.error = message
        outcome.traceback_text = traceback.format_exc()
        emit("error", {"message": message, "traceback": outcome.traceback_text})
        return outcome
    finally:
        if graph is not None:
            try:
                graph.end_checkpoint()
            except Exception:   # 清理不能掩盖结果  # noqa: BLE001
                log.exception("ending the checkpoint failed")
        outcome.elapsed = time.monotonic() - started
