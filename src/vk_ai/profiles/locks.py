from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout

from vk_ai.exceptions import ProfileLockedError, ProfileNotFoundError

# Threads of one process (the MCP server runs tools in a pool) queue up briefly instead of
# failing at once; another process holding the file lock still fails fast.
IN_PROCESS_WAIT_SECONDS = 30.0

_registry_guard = threading.Lock()
_thread_locks: dict[Path, threading.Lock] = {}
_holders: dict[Path, int] = {}


def _thread_lock(path: Path) -> threading.Lock:
    key = path.resolve()
    with _registry_guard:
        return _thread_locks.setdefault(key, threading.Lock())


@contextmanager
def profile_lock(path: Path, *, timeout: float = 0) -> Iterator[None]:
    # filelock creates missing parents, which would leave a half-made profile behind.
    if not path.parent.is_dir():
        raise ProfileNotFoundError(f"Profile '{path.parent.name}' does not exist.")
    key = path.resolve()
    local = _thread_lock(path)
    if _holders.get(key) == threading.get_ident():
        # Waiting on a lock this very thread holds can only time out.
        raise ProfileLockedError("The profile is already locked by this operation.")
    if not local.acquire(timeout=max(timeout, IN_PROCESS_WAIT_SECONDS)):
        raise ProfileLockedError("The profile is busy with another operation.")
    _holders[key] = threading.get_ident()
    try:
        # The profile may have been removed while this thread waited.
        if not path.parent.is_dir():
            raise ProfileNotFoundError(f"Profile '{path.parent.name}' does not exist.")
        lock = FileLock(path, timeout=timeout)
        try:
            with lock:
                yield
        except Timeout as exc:
            raise ProfileLockedError("The profile is busy in another process.") from exc
    finally:
        _holders.pop(key, None)
        local.release()
