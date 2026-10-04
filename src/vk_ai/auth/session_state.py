from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from vk_ai.constants import SESSION_SCHEMA_VERSION
from vk_ai.exceptions import SessionDataError
from vk_ai.profiles.manager import _atomic_json_write

BASE_BACKOFF_SECONDS: Final = 30.0
MAX_BACKOFF_SECONDS: Final = 3600.0
JITTER_RATIO: Final = 0.25

Token = Annotated[str, StringConstraints(min_length=1, max_length=4096)]


def utc_now() -> datetime:
    return datetime.now(UTC)


def backoff_delay(attempts: int, *, jitter: float | None = None) -> float:
    """Exponential backoff with jitter, so a retry never lands on a predictable beat."""
    exponent = max(0, min(attempts, 12))
    base = min(BASE_BACKOFF_SECONDS * (2**exponent), MAX_BACKOFF_SECONDS)
    spread = jitter if jitter is not None else secrets.randbelow(1000) / 1000
    delay = base * (1 - JITTER_RATIO + JITTER_RATIO * spread)
    return float(min(delay, MAX_BACKOFF_SECONDS))


class ChallengeState(BaseModel):
    """A pending VK verification, plus how long we must wait before touching VK again."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    url: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    since: datetime = Field(default_factory=utc_now)
    attempts: int = Field(default=1, ge=1)
    # Rolled once when the challenge is recorded: computing it on read would either
    # re-roll the window on every check or throw the jitter away entirely.
    delay_seconds: float = Field(default=BASE_BACKOFF_SECONDS, gt=0)

    @property
    def blocked_until(self) -> datetime:
        return self.since + timedelta(seconds=self.delay_seconds)

    def is_blocking(self, now: datetime | None = None) -> bool:
        return (now or utc_now()) < self.blocked_until


class SessionState(BaseModel):
    """Everything needed to renew a web session without asking the human again."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = SESSION_SCHEMA_VERSION
    access_token: Token | None = Field(default=None, repr=False)
    super_app_token: Token | None = Field(default=None, repr=False)
    issued_at: datetime | None = None
    last_seen_at: datetime | None = None
    challenge: ChallengeState | None = None
    proxy_fingerprint: str | None = None

    def with_challenge(self, url: str, *, now: datetime | None = None) -> SessionState:
        attempts = self.challenge.attempts + 1 if self.challenge is not None else 1
        return self.model_copy(
            update={
                "challenge": ChallengeState(
                    url=url,
                    since=now or utc_now(),
                    attempts=attempts,
                    delay_seconds=backoff_delay(attempts),
                )
            }
        )

    def cleared_challenge(self) -> SessionState:
        return self.model_copy(update={"challenge": None})

    def seen_now(self, *, now: datetime | None = None) -> SessionState:
        return self.model_copy(update={"last_seen_at": now or utc_now()})


class SessionStateStore:
    """Owner-only storage for session renewal material, kept beside the cookie jar."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> SessionState:
        if not self._path.is_file():
            return SessionState()
        try:
            payload: Any = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SessionDataError("Stored VK session state is unreadable.") from exc
        if not isinstance(payload, dict):
            raise SessionDataError("Stored VK session state has an invalid format.")
        try:
            return SessionState.model_validate(payload)
        except ValueError:
            # Not chained: a validation error echoes the offending input, i.e. the tokens.
            raise SessionDataError("Stored VK session state has an invalid format.") from None

    def save(self, state: SessionState) -> None:
        _atomic_json_write(self._path, state.model_dump(mode="json"))

    def clear(self) -> None:
        self._path.unlink(missing_ok=True)


__all__ = [
    "BASE_BACKOFF_SECONDS",
    "JITTER_RATIO",
    "MAX_BACKOFF_SECONDS",
    "ChallengeState",
    "SessionState",
    "SessionStateStore",
    "backoff_delay",
]
