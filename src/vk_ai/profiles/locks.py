from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout

from vk_ai.exceptions import ProfileLockedError


@contextmanager
def profile_lock(path: Path, *, timeout: float = 0) -> Iterator[None]:
    lock = FileLock(path, timeout=timeout)
    try:
        with lock:
            yield
    except Timeout as exc:
        raise ProfileLockedError("The profile is busy in another process.") from exc
