from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.auth.session_state import SessionState, SessionStateStore, utc_now
from vk_ai.config import proxy_fingerprint
from vk_ai.exceptions import (
    ChallengeRequiredError,
    HumanActionRequiredError,
    IdentityMismatchError,
    ReauthRequiredError,
    SessionUnavailableError,
    VKAIError,
)
from vk_ai.identity import DeviceIdentity
from vk_ai.profiles.manager import ProfileManager, ProfilePaths, _atomic_write_bytes
from vk_ai.profiles.models import Profile

SESSION_STATE_FILENAME = "session.json"


def _egress_changed(state: SessionState) -> bool:
    """VK treats a session that moves between networks as a likely hijack."""
    recorded = state.proxy_fingerprint
    return recorded is not None and recorded != proxy_fingerprint()


def _restore(path: Path, payload: bytes) -> None:
    _atomic_write_bytes(path, payload)


class SessionStage(StrEnum):
    LIVE = "live"
    RENEWED = "renewed"


class SessionOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    profile: str
    stage: SessionStage
    last_seen_at: datetime | None = None
    proxy_changed: bool = False


class Prober(Protocol):
    def __call__(self, paths: ProfilePaths, identity: DeviceIdentity) -> int | None: ...


class Refresher(Protocol):
    def __call__(
        self,
        paths: ProfilePaths,
        identity: DeviceIdentity,
        state: SessionState,
    ) -> list[dict[str, Any]]: ...


class SessionLifecycle:
    """Keeps a profile's web session usable without a human, degrading step by step.

    The order matters: a cheap authenticated request is what actually keeps VK's
    session cookie alive, so it is tried before spending the stored token, and a
    fresh QR approval is only ever the last resort.
    """

    def __init__(
        self,
        profiles: ProfileManager,
        *,
        prober: Prober,
        refresher: Refresher,
        time_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self.profiles = profiles
        self._probe = prober
        self._refresh = refresher
        self._now = time_fn

    def store(self, profile: str) -> SessionStateStore:
        paths = self.profiles.paths(profile)
        return SessionStateStore(paths.directory / SESSION_STATE_FILENAME)

    def ensure(self, profile: str) -> SessionOutcome:
        paths = self.profiles.paths(profile)
        metadata = self.profiles.get(profile)
        store = self.store(profile)
        state = store.load()
        now = self._now()

        if state.challenge is not None and state.challenge.is_blocking(now):
            raise ChallengeRequiredError(
                "A VK verification is still pending for this profile.",
                url=state.challenge.url,
            )
        if not paths.cookies.is_file():
            raise ReauthRequiredError("This profile has no saved VK session yet.")

        owner = self._probe_owner(paths, metadata.device, store, state, now)
        if owner is not None:
            self._require_owner(metadata, owner)
            store.save(state.cleared_challenge().seen_now(now=now))
            return SessionOutcome(
                profile=profile,
                stage=SessionStage.LIVE,
                last_seen_at=now,
                proxy_changed=_egress_changed(state),
            )

        if state.access_token is None:
            raise ReauthRequiredError(
                "The saved VK session expired and cannot be renewed automatically."
            )

        try:
            cookies = self._refresh(paths, metadata.device, state)
        except HumanActionRequiredError as exc:
            self._record_challenge(store, state, exc, now)
            raise ChallengeRequiredError(
                "VK asked for a verification before renewing the session.",
                url=exc.url,
            ) from exc
        except VKAIError:
            raise
        except Exception as exc:
            raise SessionUnavailableError("VK session renewal could not be completed.") from exc

        if not cookies:
            raise ReauthRequiredError("VK did not renew the session; a new QR approval is needed.")

        # Written provisionally: nothing here is trusted until the new jar answers as
        # this profile's owner, and the previous jar is put back if it does not.
        previous = paths.cookies.read_bytes()
        jar = SecureCookieConfig(profile, filename=str(paths.cookies))
        jar.cookies = cookies
        jar.save()
        try:
            renewed_owner = self._probe_owner(paths, metadata.device, store, state, now)
            if renewed_owner is None:
                raise ReauthRequiredError(
                    "VK returned a session that does not authenticate; a new QR approval is needed."
                )
            self._require_owner(metadata, renewed_owner)
        except Exception:
            _restore(paths.cookies, previous)
            raise

        store.save(state.cleared_challenge().seen_now(now=now))
        return SessionOutcome(
            profile=profile,
            stage=SessionStage.RENEWED,
            last_seen_at=now,
            proxy_changed=_egress_changed(state),
        )

    def _probe_owner(
        self,
        paths: ProfilePaths,
        identity: DeviceIdentity,
        store: SessionStateStore,
        state: SessionState,
        now: datetime,
    ) -> int | None:
        try:
            return self._probe(paths, identity)
        except HumanActionRequiredError as exc:
            self._record_challenge(store, state, exc, now)
            raise ChallengeRequiredError(
                "VK asked for a verification before continuing.",
                url=exc.url,
            ) from exc
        except VKAIError:
            raise
        except Exception as exc:
            # A network blip is not a reason to demand a new QR login.
            raise SessionUnavailableError("The VK session could not be checked right now.") from exc

    def _require_owner(self, metadata: Profile, actual: int) -> None:
        if metadata.owner_id is not None and metadata.owner_id != actual:
            raise IdentityMismatchError(
                "The saved session authenticates a different VK account than this profile owns."
            )
        if metadata.owner_id is None:
            self.profiles.save(metadata.model_copy(update={"owner_id": actual}))

    @staticmethod
    def _record_challenge(
        store: SessionStateStore,
        state: SessionState,
        exc: HumanActionRequiredError,
        now: datetime,
    ) -> None:
        store.save(state.with_challenge(exc.url or "https://vk.ru/", now=now))


__all__ = [
    "SESSION_STATE_FILENAME",
    "SessionLifecycle",
    "SessionOutcome",
    "SessionStage",
]
