"""检出目录、其 .env 以及应用自身文件所在的位置。"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT_VAR = "TRADINGAGENTS_PROJECT_ROOT"
ENV_FILE_VAR = "TRADINGAGENTS_ENV_FILE"


def find_project_root(start: Path | None = None) -> Path:
    """同时含有 ``pyproject.toml`` 与 ``tradingagents/`` 的检出目录。"""
    override = os.environ.get(PROJECT_ROOT_VAR)
    if override:
        return Path(override).expanduser().resolve()
    starts = [Path.cwd()]
    if start is not None:
        starts.insert(0, Path(start))
    starts.append(Path(__file__).resolve())
    seen: set[Path] = set()
    for raw in starts:
        path = raw if raw.is_dir() else raw.parent
        for parent in (path, *path.parents):
            if parent in seen:
                continue
            seen.add(parent)
            if (parent / "pyproject.toml").is_file() and (parent / "tradingagents").is_dir():
                return parent
    return Path.cwd().resolve()


def env_file(project_root: Path) -> Path:
    """应用读取和写入 API key 的 .env 文件。"""
    override = os.environ.get(ENV_FILE_VAR)
    if override:
        return Path(override).expanduser()
    return project_root / ".env"


def app_home() -> Path:
    """应用存放自身设置与日志的位置。"""
    return Path(os.path.expanduser("~")) / ".tradingagents"
