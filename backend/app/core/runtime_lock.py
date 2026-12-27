"""Shared lock held for the life of the web and worker processes, so offline maintenance can refuse to run beside them."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

LOCK_FILENAME = ".audicle-runtime.lock"

_held: tuple[Path, int] | None = None


class ServiceRunningError(RuntimeError):
    pass


def hold_runtime_lock(data_dir: Path) -> None:
    """Take a shared lock on the data directory for this process; repeated calls for one directory are no-ops."""
    global _held
    path = Path(data_dir) / LOCK_FILENAME
    if _held is not None and _held[0] == path:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_SH)
    if _held is not None:
        os.close(_held[1])
    _held = (path, fd)


def acquire_offline_lock(data_dir: Path) -> int:
    """Take the exclusive lock, or raise ServiceRunningError while the app or worker holds it."""
    path = Path(data_dir) / LOCK_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(fd)
        raise ServiceRunningError("Audicle is running; stop the app and the worker before offline maintenance") from exc
    return fd


def release_lock(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
