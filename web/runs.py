"""Background analysis runs and the event feed the page follows.

The desktop engine (``desktop.engine.run_analysis``) is plain Python with an
``emit`` callback; this module keeps those events in memory so the page can
replay them (a refresh, a second tab) and follow live ones over SSE.

One run at a time, as in the desktop host: the graph's data-layer config is
shared per process.
"""

from __future__ import annotations

import contextlib
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt

from web.engine import run_analysis
from web.settings import RunSettings

_md = MarkdownIt("commonmark", {"html": False})
_md.enable(["table", "strikethrough"])

RunSettingsLike = RunSettings


def render_markdown(text: str) -> str:
    """Markdown to HTML for the page; raw HTML in the source stays escaped."""
    return _md.render(text or "")


_DECISION_LABELS = (
    ("Rating", "评级"),
    ("Executive Summary", "执行摘要"),
    ("Investment Thesis", "投资论点"),
    ("Price Target", "目标价"),
    ("Time Horizon", "投资期限"),
    ("Action Plan", "行动计划"),
    ("Trading Plan", "交易计划"),
    ("Execution Plan", "执行计划"),
    ("Risk Assessment", "风险评估"),
    ("Position Sizing", "仓位安排"),
    ("Stop Loss", "止损"),
    ("Catalysts", "催化剂"),
    ("Verdict", "结论"),
    ("Decision", "决策"),
    ("Confidence", "置信度"),
    ("Summary", "摘要"),
)

_RATING_WORDS = (
    ("Overweight", "增持"),
    ("Underweight", "减持"),
    ("Buy", "买入"),
    ("Sell", "卖出"),
    ("Hold", "持有"),
    ("REVIEW", "复核"),
)

_LABEL_RE = [re.compile(rf"\*\*{re.escape(en)}\*\*\s*[:：]\s*", re.IGNORECASE) for en, _ in _DECISION_LABELS]
_LINE_LABEL_RE = [re.compile(rf"^{re.escape(en)}\s*[:：]\s*", re.MULTILINE | re.IGNORECASE) for en, _ in _DECISION_LABELS]


def localize_decision(text: str, language: str = "Chinese") -> str:
    """Rewrite the English labels and tool identifiers the PM prompt requires.

    The prompt keeps ``**Rating**:`` and vendor identifiers in English so the
    program can parse them; the reader still expects a Chinese report. This
    rewrites only those mechanical fragments — the prose is left untouched.
    English runs pass through unchanged.
    """
    lang = (language or "").strip().lower()
    if lang.startswith("english") or not text:
        return text
    out = text
    for (_, chinese), bold, line in zip(_DECISION_LABELS, _LABEL_RE, _LINE_LABEL_RE, strict=False):
        out = bold.sub(f"**{chinese}**：", out)
        out = line.sub(f"{chinese}：", out)
    out = re.sub(r"FINAL TRANSACTION PROPOSAL\s*[:：]", "最终交易建议：", out, flags=re.IGNORECASE)
    out = re.sub(r"\bclose_(\d+)_sma\b", r"\1日均线", out, flags=re.IGNORECASE)
    out = re.sub(r"\bclose_(\d+)_ema\b", r"\1日指数均线", out, flags=re.IGNORECASE)
    out = re.sub(r"\bmacd_signal\b", "MACD 信号线", out, flags=re.IGNORECASE)
    out = re.sub(r"\bmacdh\b", "MACD 柱", out, flags=re.IGNORECASE)
    out = re.sub(r"\bmacds?\b", "MACD", out, flags=re.IGNORECASE)
    out = re.sub(r"\bboll_ub\b", "布林上轨", out, flags=re.IGNORECASE)
    out = re.sub(r"\bboll_lb\b", "布林下轨", out, flags=re.IGNORECASE)
    out = re.sub(r"\bboll\b", "布林带", out, flags=re.IGNORECASE)
    out = re.sub(r"\bvwma\b", "成交量加权均线", out, flags=re.IGNORECASE)
    out = out.replace("FCF yield", "自由现金流收益率").replace("P/E", "市盈率")
    out = re.sub(r"\bcaller\b", "您", out, flags=re.IGNORECASE)
    out = re.sub(r"\bportfolio context\b", "组合上下文", out, flags=re.IGNORECASE)
    for english, chinese in _RATING_WORDS:
        out = re.sub(rf"\b{english}\b", chinese, out, flags=re.IGNORECASE)
    return out


class Run:
    """One analysis: its settings, its event history, and the terminal state."""

    def __init__(self, run_id: str, settings: RunSettings, conversation_id: str = ""):
        self.id = run_id
        self.settings = settings
        self.conversation_id = conversation_id
        self.ticker = settings.ticker
        self.trade_date = settings.trade_date
        self.analysts = settings.analyst_keys()
        self.rating = ""
        self.final_decision = ""
        self.html = ""
        self.status = "running"
        self.summary: dict[str, Any] = {}
        self.finished = False
        self.stop_event = threading.Event()
        self._events: list[dict[str, Any]] = []
        self._cond = threading.Condition()

    # -- the engine's side -------------------------------------------------

    def emit(self, kind: str, payload: Any) -> None:
        """Called from the run's worker thread for every engine event."""
        data = self._prepare(kind, payload)
        with self._cond:
            self._events.append({
                "seq": len(self._events),
                "kind": kind,
                "time": datetime.now().strftime("%H:%M:%S"),
                "data": data,
            })
            self._cond.notify_all()

    def _prepare(self, kind: str, payload: Any) -> dict:
        if not isinstance(payload, dict):
            return {"text": str(payload)}
        data = dict(payload)
        if kind in ("message", "section"):
            text = str(data.pop("content", "") or "")
            data["text"] = text
            is_final = kind == "section" and data.get("section") == "final_trade_decision"
            html_text = text
            if is_final:
                self.final_decision = text
                html_text = localize_decision(text, self.settings.output_language)
            data["html"] = render_markdown(html_text)
        elif kind == "report":
            # The full report page is served separately, not over the event feed.
            self.html = str(data.pop("html", "") or "")
            self.rating = str(data.get("rating") or "")
        return data

    # -- the page's side ---------------------------------------------------

    def wait(self, after: int, timeout: float = 15.0) -> tuple[list[dict], bool]:
        """Events after index ``after``; waits up to ``timeout`` for more."""
        with self._cond:
            if len(self._events) <= after and not self.finished:
                self._cond.wait(timeout)
            events = self._events[after:] if after < len(self._events) else []
            return events, self.finished

    def finish(self, status: str, summary: dict[str, Any]) -> None:
        with self._cond:
            self.status = status
            self.summary = summary
            self.finished = True
            self._cond.notify_all()

    def events(self) -> list[dict[str, Any]]:
        """A snapshot of the event feed, for saving a replayable trace."""
        with self._cond:
            return list(self._events)

    @property
    def event_count(self) -> int:
        with self._cond:
            return len(self._events)


class RunManager:
    """One active run at a time; finished runs stay readable for the page."""

    MAX_RUNS = 12

    def __init__(self, env_path: Path, on_finish=None):
        self.env_path = env_path
        self._on_finish = on_finish
        self._lock = threading.Lock()
        self._runs: dict[str, Run] = {}
        self._order: list[str] = []
        self._active: str | None = None

    def start(self, settings: RunSettings, conversation_id: str = "") -> Run:
        """Start an analysis; raises RuntimeError while another one runs."""
        with self._lock:
            active = self._runs.get(self._active) if self._active else None
            if active is not None and not active.finished:
                raise RuntimeError("an analysis is already running")
            run = Run(uuid.uuid4().hex[:12], settings, conversation_id)
            self._runs[run.id] = run
            self._order.append(run.id)
            self._active = run.id
            while len(self._order) > self.MAX_RUNS:
                oldest = self._order.pop(0)
                if oldest != self._active:
                    self._runs.pop(oldest, None)
            threading.Thread(
                target=self._work, args=(run,), daemon=True, name=f"ta-web-{run.id}"
            ).start()
            return run

    def get(self, run_id: str) -> Run | None:
        with self._lock:
            return self._runs.get(run_id)

    def active(self) -> Run | None:
        with self._lock:
            run = self._runs.get(self._active) if self._active else None
            return run if run is not None and not run.finished else None

    def last_decided(self) -> Run | None:
        """The most recent run that reached a final decision, if any."""
        with self._lock:
            runs = [self._runs[rid] for rid in reversed(self._order) if rid in self._runs]
        for run in runs:
            if run.final_decision:
                return run
        return None

    # -- worker ------------------------------------------------------------

    def _work(self, run: Run) -> None:
        try:
            outcome = run_analysis(
                run.settings,
                run.emit,
                should_stop=run.stop_event.is_set,
                env_path=self.env_path,
            )
        except Exception as exc:  # run_analysis should never raise; keep the page alive
            run.emit("error", {"message": str(exc), "traceback": ""})
            run.emit("done", {"ok": False, "error": str(exc)})
            payload = {"ok": False, "error": str(exc)}
            run.finish("failed", payload)
            self._notify_finish(run, payload)
            return

        if outcome.cancelled:
            status = "cancelled"
            payload: dict[str, Any] = {"ok": False, "cancelled": True}
        elif outcome.ok:
            status = "done"
            payload = {"ok": True}
        else:
            status = "failed"
            payload = {"ok": False, "error": outcome.error}
        payload.update({
            "rating": outcome.rating,
            "elapsed": round(outcome.elapsed, 1),
            "report_url": f"/api/runs/{run.id}/report" if run.html else "",
            "report_dir": outcome.report_dir,
            "html_path": outcome.html_path,
            "markdown_path": outcome.markdown_path,
        })
        run.emit("done", payload)
        run.finish(status, payload)
        self._notify_finish(run, payload)

    def _notify_finish(self, run: Run, payload: dict[str, Any]) -> None:
        """Persist the outcome when a callback is set; never break the run path."""
        if self._on_finish is None:
            return
        with contextlib.suppress(Exception):
            self._on_finish(run, payload)
