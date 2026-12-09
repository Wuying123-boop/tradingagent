"""LangGraph 检查点支持，使分析运行可以断点续跑。

每个 ticker 一个 SQLite 数据库，避免并发 ticker 相互争抢。
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from tradingagents.dataflows.symbols import safe_ticker_component


def _db_path(data_dir: str | Path, ticker: str) -> Path:
    """返回 ticker 对应的 SQLite 检查点数据库路径。"""
    # 拒绝会逃逸出 checkpoints 目录的 ticker 值。
    safe = safe_ticker_component(ticker).upper()
    p = Path(data_dir) / "checkpoints"
    p.mkdir(parents=True, exist_ok=True)
    return p / f"{safe}.db"


def thread_id(ticker: str, date: str, signature: str = "") -> str:
    """ticker+日期组合的确定性 thread ID。

    ``signature`` 把影响图结构的运行选择也折入 ID，使在不同图下恢复运行时
    无法复用该检查点（#1089）；省略它则保持旧的 ID 形式。
    """
    base = f"{ticker.upper()}:{date}"
    if signature:
        base = f"{base}:{signature}"
    return hashlib.sha256(base.encode()).hexdigest()[:16]


@contextmanager
def get_checkpointer(data_dir: str | Path, ticker: str) -> Generator[SqliteSaver, None, None]:
    """产出由单 ticker 数据库支撑的 SqliteSaver 的上下文管理器。"""
    db = _db_path(data_dir, ticker)
    conn = sqlite3.connect(str(db), check_same_thread=False)
    try:
        saver = SqliteSaver(conn)
        saver.setup()
        yield saver
    finally:
        conn.close()


def checkpoint_step(data_dir: str | Path, ticker: str, date: str, signature: str = "") -> int | None:
    """返回最新检查点的步数；不存在时返回 None。"""
    db = _db_path(data_dir, ticker)
    if not db.exists():
        return None
    tid = thread_id(ticker, date, signature)
    with get_checkpointer(data_dir, ticker) as saver:
        config = {"configurable": {"thread_id": tid}}
        cp = saver.get_tuple(config)
        if cp is None:
            return None
        return cp.metadata.get("step")


def clear_all_checkpoints(data_dir: str | Path) -> int:
    """删除所有检查点数据库，返回删除的数据库数量。

    SQLite 会把已提交状态保存在数据库旁的 ``-wal`` 与 ``-shm`` 文件里，
    因此只删 ``.db`` 会留下一个“已清除”但数据仍在磁盘上的检查点。
    """
    cp_dir = Path(data_dir) / "checkpoints"
    if not cp_dir.exists():
        return 0
    dbs = list(cp_dir.glob("*.db"))
    for db in dbs:
        for path in (db, *cp_dir.glob(f"{db.name}-*")):
            path.unlink(missing_ok=True)
    return len(dbs)


def clear_checkpoint(data_dir: str | Path, ticker: str, date: str, signature: str = "") -> None:
    """通过删除该 thread 的行，移除特定 ticker+日期的检查点。"""
    db = _db_path(data_dir, ticker)
    if not db.exists():
        return
    tid = thread_id(ticker, date, signature)
    conn = sqlite3.connect(str(db))
    try:
        for table in ("writes", "checkpoints"):
            conn.execute(f"DELETE FROM {table} WHERE thread_id = ?", (tid,))
        conn.commit()
    except sqlite3.OperationalError:
        pass
    finally:
        conn.close()
