"""Cross-platform advisory file locks used by the app and team runner setup."""

from __future__ import annotations

import errno
import os
from typing import BinaryIO

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None


class LockTimeout(TimeoutError):
    """Another process held a lock longer than the caller waits. Its message is for the person, in plain Chinese: a
    route answers it with 409 (httpkit.Kit.guarded), not a 500."""


def prepare(fh: BinaryIO) -> None:
    """Ensure the lock file has one byte for Windows byte-range locking."""
    if _msvcrt is None:
        return
    fh.seek(0, os.SEEK_END)
    if fh.tell() == 0:
        fh.write(b"\0")
        fh.flush()
    fh.seek(0)


def try_lock(fh: BinaryIO) -> bool:
    """Acquire an exclusive lock without waiting."""
    prepare(fh)
    try:
        if _fcntl is not None:
            _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        elif _msvcrt is not None:
            _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
        else:
            return True
        return True
    except BlockingIOError:
        return False
    except OSError as exc:
        # POSIX EAGAIN/EACCES and Windows ERROR_LOCK_VIOLATION are contention;
        # a different I/O failure must reach the caller instead of spinning forever.
        if exc.errno in (errno.EACCES, errno.EAGAIN) or getattr(exc, "winerror", None) in (33, 36):
            return False
        raise


def unlock(fh: BinaryIO) -> None:
    """Release a lock previously acquired by :func:`try_lock`."""
    try:
        if _fcntl is not None:
            _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
        elif _msvcrt is not None:
            fh.seek(0)
            _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
