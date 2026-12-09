"""窗口在两次启动之间记住的内容。

独立文件，与 CLI 的 ``cli_prefs.json`` 相邻：窗口记住终端用不到的东西
（窗口几何、设置页），而运行表单首次启动时仍会从 CLI 的上次运行取初值。

文件不可读或损坏时按无设置处理，绝不让错误挡在用户面前；保存失败
（主目录只读、磁盘已满）同样被吞掉，出于同样的考虑。
"""

from __future__ import annotations

import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path

from desktop.paths import app_prefs_path

DEFAULTS: dict = {
    "window": {"width": 1400, "height": 920},
    "last_page": 0,
    "form": {
        "ticker": "",
        "output_language": "Chinese",
        "research_depth": 1,
        "analysts": ["market", "social", "news", "fundamentals"],
        "llm_provider": "openai",
        "quick_think_llm": "gpt-6-luna",
        "deep_think_llm": "gpt-6-sol",
        "backend_url": "",
        "region": "",
        "google_thinking_level": "",
        "openai_reasoning_effort": "",
        "anthropic_effort": "",
        "checkpoint": False,
        "save_report": True,
        "html_report": True,
        "portfolio_path": "",
    },
    "config": {
        "results_dir": "",
        "data_cache_dir": "",
        "memory_log_path": "",
        "temperature": None,
        "max_tokens": None,
        "llm_max_retries": None,
        "max_tool_rounds": None,
        "holding_period_days": None,
        "benchmark_ticker": "",
        "checkpoint_enabled": False,
        "data_preset": "",
        "data_vendors": {},
    },
}


def _merge(base: dict, override) -> dict:
    """把 ``override`` 原地递归叠加到 ``base`` 上。"""
    if not isinstance(override, dict):
        return base
    for key, value in override.items():
        if isinstance(base.get(key), dict) and isinstance(value, dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load(path: Path | None = None) -> dict:
    """记住的设置，缺失或不可读的部分用默认值补齐。"""
    data = deepcopy(DEFAULTS)
    try:
        raw = json.loads((path or app_prefs_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if isinstance(raw, dict):
        _merge(data, raw)
    return data


def save(prefs: dict, path: Path | None = None) -> None:
    """原子地写入设置，写入失败时保留旧文件。"""
    target = path or app_prefs_path()
    temp = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=target.parent, delete=False, prefix="desktop_prefs-"
        ) as handle:
            json.dump(prefs, handle, ensure_ascii=False, indent=2)
            temp = Path(handle.name)
        os.replace(temp, target)
    except OSError:
        if temp is not None:
            temp.unlink(missing_ok=True)
