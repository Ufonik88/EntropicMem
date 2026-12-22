"""Real provider/MCP process liveness (3.0.6 card 7.2).

The v2 engine's ``<db>.lock`` is held only during a write and a v3 store
never takes it, so probing it cannot answer "is a provider open on this
store?". Each provider or MCP process instead takes a ``FileLock`` on its own
file under ``<db dir>/live/<pid>-<random>.lock`` at ``initialize`` and keeps
it until ``shutdown``. The OS drops the lock if the process dies; the leftover
file is removed by the next liveness probe.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Optional, Tuple

from ..util.fsperm import chmod_posix
from .locking import FileLock

LIVE_DIR_NAME = "live"
_SUFFIX = ".lock"


def live_dir(db_path: "os.PathLike[str] | str") -> Path:
    return Path(db_path).resolve().parent / LIVE_DIR_NAME


def acquire_live_lock(db_path: "os.PathLike[str] | str") -> Tuple[FileLock, Path]:
    """Take this process's live-session lock; return ``(lock, path)``."""
    directory = live_dir(db_path)
    directory.mkdir(parents=True, exist_ok=True)
    chmod_posix(directory, 0o700)
    last_error: Optional[BaseException] = None
    for _ in range(16):
        path = directory / f"{os.getpid()}-{os.urandom(6).hex()}{_SUFFIX}"
        lock = FileLock(path)
        try:
            if lock.acquire(blocking=False):
                chmod_posix(path, 0o600)
                return lock, path
        except BaseException as exc:  # noqa: BLE001 - retry another name
            last_error = exc
        lock.close()
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
    raise RuntimeError(f"could not create a live lock in {directory}") from last_error


def release_live_lock(lock: Optional[FileLock], path: Optional[Path]) -> None:
    """Release and remove one live-session lock; safe to call twice."""
    try:
        if lock is not None:
            lock.close()
    finally:
        if path is not None:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)


def provider_running(db_path: "os.PathLike[str] | str") -> bool:
    """True while a provider/MCP process holds a live lock for this store.

    Also probes the legacy ``<db>.lock`` (the v2 write lock and existing
    callers) so a write in progress still counts as "running". Unlocked
    leftovers in ``live/`` — a killed process — are removed as they are found.
    """
    path = Path(db_path)
    legacy = path.parent / f"{path.name}{_SUFFIX}"
    if FileLock.probe(legacy):
        return True
    directory = path.parent / LIVE_DIR_NAME
    if not directory.is_dir():
        return False
    for entry in directory.glob(f"*{_SUFFIX}"):
        if FileLock.probe(entry):
            return True
        with contextlib.suppress(OSError):
            entry.unlink(missing_ok=True)
    return False
