from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from vk_ai.auth.lifecycle import SessionLifecycle, SessionOutcome, SessionStage
from vk_ai.auth.session_state import SessionState, SessionStateStore
from vk_ai.exceptions import (
    ChallengeRequiredError,
    HumanActionRequiredError,
    IdentityMismatchError,
    ReauthRequiredError,
    SessionUnavailableError,
)
from vk_ai.profiles.manager import ProfileManager

NOW = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)
CHALLENGE_URL = "https://id.vk.ru/not_robot_captcha?token=x"


class Recorder:
    def __init__(
        self,
        *,
        alive: bool = True,
        probe_error: Exception | None = None,
        renewed: list[dict[str, Any]] | None = None,
    ) -> None:
        self.alive = alive
        self.probe_error = probe_error
        self.renewed = renewed
        self.probes = 0
        self.refreshes = 0

    def probe(self, _paths: Any, _identity: Any) -> int | None:
        self.probes += 1
        if self.probe_error is not None:
            raise self.probe_error
        return 42 if self.alive else None

    def refresh(self, _paths: Any, _identity: Any, _state: SessionState) -> list[dict[str, Any]]:
        self.refreshes += 1
        if self.renewed is None:
            raise AssertionError("refresh should not have been reached")
        return self.renewed


def build(
    tmp_path: Path, recorder: Recorder, state: SessionState | None = None
) -> tuple[SessionLifecycle, ProfileManager]:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    paths = profiles.paths("personal")
    paths.cookies.write_text('{"schema_version": 1, "cookies": []}', encoding="utf-8")
    if state is not None:
        SessionStateStore(paths.directory / "session.json").save(state)
    lifecycle = SessionLifecycle(
        profiles,
        prober=recorder.probe,
        refresher=recorder.refresh,
        time_fn=lambda: NOW,
    )
    return lifecycle, profiles


def test_live_session_is_returned_without_any_renewal(tmp_path: Path) -> None:
    recorder = Recorder(alive=True)
    lifecycle, _ = build(tmp_path, recorder)

    outcome = lifecycle.ensure("personal")

    assert isinstance(outcome, SessionOutcome)
    assert outcome.stage is SessionStage.LIVE
    assert recorder.refreshes == 0


def test_live_session_records_when_it_was_last_seen(tmp_path: Path) -> None:
    lifecycle, profiles = build(tmp_path, Recorder(alive=True))

    lifecycle.ensure("personal")

    state = SessionStateStore(profiles.paths("personal").directory / "session.json").load()
    assert state.last_seen_at == NOW


def test_dead_session_is_renewed_from_the_stored_token(tmp_path: Path) -> None:
    probes: list[bool] = [False, True]
    recorder = Recorder(alive=False, renewed=[{"name": "remixsid", "value": "fresh"}])
    recorder.probe = lambda _paths, _identity: 42 if probes.pop(0) else None  # type: ignore[method-assign]
    lifecycle, profiles = build(tmp_path, recorder, SessionState(access_token="stored-token"))

    outcome = lifecycle.ensure("personal")

    assert outcome.stage is SessionStage.RENEWED
    assert recorder.refreshes == 1
    stored = profiles.paths("personal").cookies.read_text(encoding="utf-8")
    assert "remixsid" in stored


def test_dead_session_without_a_token_asks_for_reauth_without_calling_vk(
    tmp_path: Path,
) -> None:
    recorder = Recorder(alive=False)
    lifecycle, _ = build(tmp_path, recorder)

    with pytest.raises(ReauthRequiredError):
        lifecycle.ensure("personal")

    assert recorder.refreshes == 0


def test_failed_renewal_falls_back_to_reauth(tmp_path: Path) -> None:
    recorder = Recorder(alive=False, renewed=[])
    lifecycle, _ = build(tmp_path, recorder, SessionState(access_token="stored-token"))

    with pytest.raises(ReauthRequiredError):
        lifecycle.ensure("personal")


def test_challenge_during_probe_is_recorded_and_raised(tmp_path: Path) -> None:
    recorder = Recorder(probe_error=HumanActionRequiredError("verify", url=CHALLENGE_URL))
    lifecycle, profiles = build(tmp_path, recorder)

    with pytest.raises(ChallengeRequiredError) as raised:
        lifecycle.ensure("personal")

    state = SessionStateStore(profiles.paths("personal").directory / "session.json").load()
    assert state.challenge is not None
    assert state.challenge.attempts == 1
    assert raised.value.url == CHALLENGE_URL


def test_pending_challenge_short_circuits_without_touching_vk(tmp_path: Path) -> None:
    recorder = Recorder(alive=True)
    pending = SessionState().with_challenge(CHALLENGE_URL, now=NOW)
    lifecycle, _ = build(tmp_path, recorder, pending)

    with pytest.raises(ChallengeRequiredError):
        lifecycle.ensure("personal")

    assert recorder.probes == 0


def test_expired_challenge_backoff_allows_another_attempt(tmp_path: Path) -> None:
    recorder = Recorder(alive=True)
    stale = SessionState().with_challenge(CHALLENGE_URL, now=NOW - timedelta(days=1))
    lifecycle, _ = build(tmp_path, recorder, stale)

    outcome = lifecycle.ensure("personal")

    assert outcome.stage is SessionStage.LIVE
    assert recorder.probes == 1


def test_successful_probe_clears_a_stale_challenge(tmp_path: Path) -> None:
    stale = SessionState().with_challenge(CHALLENGE_URL, now=NOW - timedelta(days=1))
    lifecycle, profiles = build(tmp_path, Recorder(alive=True), stale)

    lifecycle.ensure("personal")

    state = SessionStateStore(profiles.paths("personal").directory / "session.json").load()
    assert state.challenge is None


def test_repeated_challenges_extend_the_backoff(tmp_path: Path) -> None:
    recorder = Recorder(probe_error=HumanActionRequiredError("verify", url=CHALLENGE_URL))
    stale = SessionState().with_challenge(CHALLENGE_URL, now=NOW - timedelta(days=1))
    lifecycle, profiles = build(tmp_path, recorder, stale)

    with pytest.raises(ChallengeRequiredError):
        lifecycle.ensure("personal")

    state = SessionStateStore(profiles.paths("personal").directory / "session.json").load()
    assert state.challenge is not None
    assert state.challenge.attempts == 2


def test_missing_cookie_file_asks_for_the_first_login(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    lifecycle = SessionLifecycle(profiles, prober=Recorder().probe, refresher=Recorder().refresh)

    with pytest.raises(ReauthRequiredError):
        lifecycle.ensure("personal")


def test_renewed_cookies_are_verified_before_being_trusted(tmp_path: Path) -> None:
    # VK can hand back a cookie set that does not actually authenticate anything.
    probes: list[bool] = [False, False]
    recorder = Recorder(alive=False, renewed=[{"name": "remixsid", "value": "fresh"}])

    def probe(_paths: Any, _identity: Any) -> int | None:
        return 42 if probes.pop(0) else None

    recorder.probe = probe  # type: ignore[method-assign]
    lifecycle, _ = build(tmp_path, recorder, SessionState(access_token="stored-token"))

    with pytest.raises(ReauthRequiredError):
        lifecycle.ensure("personal")


def test_renewal_is_reported_only_when_the_new_session_answers(tmp_path: Path) -> None:
    probes: list[bool] = [False, True]
    recorder = Recorder(alive=False, renewed=[{"name": "remixsid", "value": "fresh"}])

    def probe(_paths: Any, _identity: Any) -> int | None:
        return 42 if probes.pop(0) else None

    recorder.probe = probe  # type: ignore[method-assign]
    lifecycle, _ = build(tmp_path, recorder, SessionState(access_token="stored-token"))

    assert lifecycle.ensure("personal").stage is SessionStage.RENEWED


def test_live_session_belonging_to_another_account_is_refused(tmp_path: Path) -> None:
    recorder = Recorder(alive=True)
    recorder.probe = lambda _paths, _identity: 999  # type: ignore[method-assign]
    lifecycle, profiles = build(tmp_path, recorder)
    profiles.save(profiles.get("personal").model_copy(update={"owner_id": 42}))

    with pytest.raises(IdentityMismatchError):
        lifecycle.ensure("personal")


@pytest.mark.parametrize("renewed", [False, True])
def test_ensure_pins_the_verified_owner_and_rejects_a_later_account_switch(
    tmp_path: Path, renewed: bool
) -> None:
    probes: list[int | None] = [None, 42, 999] if renewed else [42, 999]
    recorder = Recorder(renewed=[{"name": "remixsid", "value": "fresh"}])
    recorder.probe = lambda _paths, _identity: probes.pop(0)  # type: ignore[method-assign]
    lifecycle, profiles = build(tmp_path, recorder, SessionState(access_token="stored-token"))

    outcome = lifecycle.ensure("personal")

    assert outcome.stage is (SessionStage.RENEWED if renewed else SessionStage.LIVE)
    assert profiles.get("personal").owner_id == 42
    with pytest.raises(IdentityMismatchError):
        lifecycle.ensure("personal")


def test_renewal_returning_another_account_is_refused_and_rolled_back(tmp_path: Path) -> None:
    probes: list[int | None] = [None, 999]
    recorder = Recorder(alive=False, renewed=[{"name": "remixsid", "value": "fresh"}])
    recorder.probe = lambda _paths, _identity: probes.pop(0)  # type: ignore[method-assign]
    lifecycle, profiles = build(tmp_path, recorder, SessionState(access_token="stored-token"))
    profiles.save(profiles.get("personal").model_copy(update={"owner_id": 42}))
    original = profiles.paths("personal").cookies.read_text(encoding="utf-8")

    with pytest.raises(IdentityMismatchError):
        lifecycle.ensure("personal")

    assert profiles.paths("personal").cookies.read_text(encoding="utf-8") == original


def test_failed_verification_restores_the_previous_cookie_file(tmp_path: Path) -> None:
    probes: list[int | None] = [None, None]
    recorder = Recorder(alive=False, renewed=[{"name": "remixsid", "value": "fresh"}])
    recorder.probe = lambda _paths, _identity: probes.pop(0)  # type: ignore[method-assign]
    lifecycle, profiles = build(tmp_path, recorder, SessionState(access_token="stored-token"))
    original = profiles.paths("personal").cookies.read_text(encoding="utf-8")

    with pytest.raises(ReauthRequiredError):
        lifecycle.ensure("personal")

    assert profiles.paths("personal").cookies.read_text(encoding="utf-8") == original


def test_a_network_failure_is_not_reported_as_needing_a_new_login(tmp_path: Path) -> None:
    import requests

    recorder = Recorder(probe_error=requests.RequestException("network down"))
    lifecycle, _ = build(tmp_path, recorder)

    with pytest.raises(SessionUnavailableError):
        lifecycle.ensure("personal")


def test_a_network_failure_does_not_record_a_challenge(tmp_path: Path) -> None:
    import requests

    recorder = Recorder(probe_error=requests.RequestException("network down"))
    lifecycle, profiles = build(tmp_path, recorder)

    with pytest.raises(SessionUnavailableError):
        lifecycle.ensure("personal")

    directory = profiles.paths("personal").directory
    assert SessionStateStore(directory / "session.json").load().challenge is None


def test_outcome_flags_a_changed_egress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vk_ai.auth.lifecycle.proxy_fingerprint", lambda: "other.example:1080")
    state = SessionState(proxy_fingerprint="origin.example:1080")
    lifecycle, _ = build(tmp_path, Recorder(alive=True), state)

    assert lifecycle.ensure("personal").proxy_changed is True


def test_outcome_does_not_flag_a_matching_egress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("vk_ai.auth.lifecycle.proxy_fingerprint", lambda: "origin.example:1080")
    state = SessionState(proxy_fingerprint="origin.example:1080")
    lifecycle, _ = build(tmp_path, Recorder(alive=True), state)

    assert lifecycle.ensure("personal").proxy_changed is False


def test_outcome_does_not_flag_an_unrecorded_egress(tmp_path: Path) -> None:
    lifecycle, _ = build(tmp_path, Recorder(alive=True), SessionState())

    assert lifecycle.ensure("personal").proxy_changed is False
