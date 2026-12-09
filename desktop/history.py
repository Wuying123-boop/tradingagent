"""回读此前运行留在磁盘上的成果。

列出两种形态，因为应用两者都写：``results_dir/reports/`` 下保存的报告树，
以及 ``TradingAgentsGraph`` 写在 ``results_dir/<ticker>/TradingAgentsStrategy_logs/``
下的状态日志。未保存报告的运行仍可从状态日志读取，因此运行产生的任何东西
都不会因为一个勾选框而丢失。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tradingagents.agents.rating import run_rating

REPORTS_SUBDIR = "reports"
STATE_LOG_DIR = "TradingAgentsStrategy_logs"
STATE_LOG_PREFIX = "full_states_log_"
# 为填充评级而读取每个状态日志的 JSON，会让历史列表的开销随应用运行次数
# 增长；超过这个大小就把评级留给预览，预览反正会读该文件。
RATING_READ_LIMIT = 1_000_000


@dataclass(frozen=True)
class HistoryEntry:
    """一次运行在磁盘上的产物。"""

    kind: str        # "报告"（保存的报告树）或 "记录"（状态日志）
    path: Path       # 报告目录，或状态日志文件
    ticker: str
    trade_date: str
    rating: str
    modified: float

    @property
    def title(self) -> str:
        return f"{self.ticker or '—'} · {self.trade_date or '—'}"

    @property
    def subtitle(self) -> str:
        stamp = datetime.fromtimestamp(self.modified).strftime("%Y-%m-%d %H:%M")
        return f"{self.kind} · {stamp}"

    @property
    def sort_key(self) -> tuple[float, str]:
        return (self.modified, self.title)


def _report_header(markdown: Path) -> tuple[str, str, str]:
    """从报告头部行读出 (ticker, 日期, 评级)。"""
    try:
        head = markdown.read_text(encoding="utf-8").splitlines()[:16]
    except OSError:
        return "", "", ""
    ticker = date = rating = ""
    for line in head:
        if line.startswith("# Trading Analysis Report:"):
            ticker = line.split(":", 1)[1].strip()
        elif line.startswith("- Analysis date:"):
            date = line.split(":", 1)[1].strip()
        elif line.startswith("- Rating:"):
            rating = line.split(":", 1)[1].strip()
    return ticker, date, rating


def _state_rating(path: Path) -> str:
    """状态日志中存储的评级；不值得读取时返回 ""。"""
    try:
        if path.stat().st_size > RATING_READ_LIMIT:
            return ""
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    stored = data.get("final_rating")
    if isinstance(stored, str) and stored:
        return stored
    try:
        return run_rating(data)
    except Exception:   # 畸形日志不能弄坏列表  # noqa: BLE001
        return ""


def scan(results_dir: Path, limit: int = 400) -> list[HistoryEntry]:
    """``results_dir`` 下所有报告树与状态日志，最新的在前。"""
    root = Path(results_dir)
    entries: list[HistoryEntry] = []

    reports_root = root / REPORTS_SUBDIR
    if reports_root.is_dir():
        for folder in reports_root.iterdir():
            if not folder.is_dir() or folder.name.startswith("."):
                continue
            page = folder / "complete_report.html"
            markdown = folder / "complete_report.md"
            if not page.is_file() and not markdown.is_file():
                continue
            ticker, date, rating = _report_header(markdown) if markdown.is_file() else ("", "", "")
            if not ticker:
                ticker = folder.name.split("_")[0]
            try:
                modified = folder.stat().st_mtime
            except OSError:
                continue
            entries.append(HistoryEntry("报告", folder, ticker, date, rating, modified))

    if root.is_dir():
        for ticker_dir in root.iterdir():
            if not ticker_dir.is_dir() or ticker_dir.name.startswith("."):
                continue
            logs = ticker_dir / STATE_LOG_DIR
            if not logs.is_dir():
                continue
            for log_file in logs.glob(f"{STATE_LOG_PREFIX}*.json"):
                trade_date = log_file.stem.removeprefix(STATE_LOG_PREFIX)
                try:
                    modified = log_file.stat().st_mtime
                except OSError:
                    continue
                entries.append(HistoryEntry(
                    "记录", log_file, ticker_dir.name, trade_date,
                    _state_rating(log_file), modified,
                ))

    entries.sort(key=lambda entry: entry.sort_key, reverse=True)
    return entries[:limit]


def memory_log_text(path: Path) -> str:
    """记忆日志的 markdown 内容；尚不存在时返回空字符串。"""
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""
