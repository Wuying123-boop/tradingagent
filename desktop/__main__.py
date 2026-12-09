"""``python -m desktop``：Electron 外壳与之通信的 stdio 宿主。

这里的顺序很重要：pythonw 没有控制台，所以先给输出流安排去处；然后定位
检出目录并加载其 .env，因为 ``tradingagents`` 在导入时依据环境构建
``DEFAULT_CONFIG``。
"""

from __future__ import annotations

import os
import sys
from contextlib import suppress
from pathlib import Path

_STREAM = None


def _prepare_streams() -> None:
    """在没有控制台时，给会打印的库一个可写的地方。"""
    global _STREAM
    if sys.stdout is not None and sys.stderr is not None:
        return
    from desktop.paths import app_log_path

    path = app_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _STREAM = open(path, "a", encoding="utf-8", buffering=1)   # noqa: SIM115 - lives for the process
    if sys.stdout is None:
        sys.stdout = _STREAM
    if sys.stderr is None:
        sys.stderr = _STREAM


def _prepare_environment(project_root: Path) -> None:
    """在导入会读取 .env 的包之前，先加载检出目录的 .env。"""
    os.environ.setdefault("TRADINGAGENTS_PROJECT_ROOT", str(project_root))
    # 用户输入的相对路径（组合文件、结果目录）按检出目录解析，
    # 与在其根目录运行 CLI 时一致。
    with suppress(OSError):
        os.chdir(project_root)
    from dotenv import load_dotenv

    for name in (".env", ".env.enterprise"):
        candidate = project_root / name
        if candidate.is_file():
            load_dotenv(candidate, override=False)


def main() -> int:
    """启动 stdio 宿主；返回进程退出码。"""
    _prepare_streams()
    from desktop.paths import find_project_root

    project_root = find_project_root()
    _prepare_environment(project_root)
    from desktop.host import serve

    serve(project_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
