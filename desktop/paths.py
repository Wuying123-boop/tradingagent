"""检出目录、其 .env 以及应用自身文件所在的位置。

桌面快捷方式启动进程时工作目录并不相关，而安装的 wheel 位于 site-packages，
所以两者都不作假设：主动查找检出目录，并在导入 ``tradingagents`` 之前
加载其 .env。
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT_VAR = "TRADINGAGENTS_PROJECT_ROOT"
ENV_FILE_VAR = "TRADINGAGENTS_ENV_FILE"


def find_project_root(start: Path | None = None) -> Path:
    """同时含有 ``pyproject.toml`` 与 ``tradingagents/`` 的检出目录。

    顺序：显式环境变量，其次给定的起点路径、工作目录，最后是本文件自身
    位置（wheel 的 site-packages 没有这两个标记，因此搜索会落到工作目录）。
    """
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
    """应用存放自身设置与日志的位置，与 CLI 的文件相邻。"""
    return Path(os.path.expanduser("~")) / ".tradingagents"


def app_prefs_path() -> Path:
    """桌面应用记住的设置（与 CLI 的分开）。"""
    return app_home() / "desktop_prefs.json"


def app_log_path() -> Path:
    """应用自身的日志，使 pythonw 下的崩溃仍可诊断。"""
    return app_home() / "desktop.log"


def temp_report_dir() -> Path:
    """渲染好的报告预览写入的位置，供 web 视图加载。"""
    root = Path(os.environ.get("TEMP") or os.environ.get("TMP") or app_home())
    return root / "tradingagents-desktop"
