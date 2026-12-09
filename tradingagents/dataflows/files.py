"""整份写入的文件，以及并发写入时同一时刻只由一个写者持有。"""

import errno
import logging
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)


def replace_file(path, write: Callable[[str], None]) -> None:
    """先写到紧邻的一个唯一命名临时文件，再把它换到位。

    读方看到的是旧文件或新文件，绝不会看到写了一半的内容；同一路径的两个写者
    （工具调用是并发执行的）也绝不会共用同一个临时文件。
    ``write`` 收到临时文件路径并创建该文件，因此它能拿到常规权限。
    这个文件是缓存：如果另一个读方正持着它打开（Windows 上），
    则保留旧文件、跳过本次写入。
    """
    path = Path(path)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        write(str(temp))
        os.replace(temp, path)
    except PermissionError as exc:
        temp.unlink(missing_ok=True)
        logger.warning("Kept the cached %s; it is in use (%s)", path.name, exc)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


@contextmanager
def locked(path, wait: bool = True) -> Iterator[bool]:
    """让 ``path`` 同一时刻只被一个写者持有，跨线程跨进程生效。

    用于“读出、修改、写回”的文件：没有锁时，两个写者各自读到同一份文本，
    第二次写入会覆盖掉第一次的修改。锁加在 ``path`` 旁边的 ``.lock`` 文件上。
    产出是否拿到了锁：传入 ``wait=False`` 时，不会等待别人持有的锁，
    该块在未持锁的状态下运行。
    """
    with open(f"{path}.lock", "a+b") as handle:
        hold = _hold_windows if os.name == "nt" else _hold_posix
        with hold(handle, wait) as acquired:
            yield acquired


@contextmanager
def _hold_posix(handle, wait: bool = True) -> Iterator[bool]:
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _hold_windows(handle, wait: bool = True) -> Iterator[bool]:
    import msvcrt

    handle.seek(0)
    while True:
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            break
        except OSError as exc:
            if not wait and exc.errno in (errno.EACCES, errno.EDEADLK):
                yield False   # 另一个写者正持着它
                return
            # LK_LOCK 在别人持有约十秒后放弃；
            # 除此之外的任何失败都不是等待。
            if exc.errno != errno.EDEADLK:
                raise
    try:
        yield True
    finally:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
