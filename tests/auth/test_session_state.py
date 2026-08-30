from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vk_ai.auth.session_state import (
    MAX_BACKOFF_SECONDS,
    ChallengeState,
    SessionState,
    SessionStateStore,
    backoff_delay,
)
from vk_ai.exceptions import SessionDataError


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_missing_state_file_reads_as_empty_state(tmp_path: Path) -> None:
    store = SessionStateStore(tmp_path / "session.json")

    state = store.load()

    assert state.access_token is None
    assert state.challenge is None


def test_state_round_trips_through_disk(tmp_path: Path) -> None:
    store = SessionStateStore(tmp_path / "session.json")
    issued = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)

    store.save(
        SessionState(
            access_token="secret-token",
            super_app_token="secret-super",
            issued_at=issued,
            proxy_fingerprint="proxy.example:1080",
        )
    )
    restored = store.load()

    assert restored.access_token == "secret-token"
    assert restored.super_app_token == "secret-super"
    assert restored.issued_at == issued
    assert restored.proxy_fingerprint == "proxy.example:1080"


def test_state_file_is_owner_only(tmp_path: Path) -> None:
    store = SessionStateStore(tmp_path / "session.json")

    store.save(SessionState(access_token="secret-token"))

    if os.name != "nt":
        assert mode(store.path) == 0o600


def test_tokens_never_appear_in_the_model_repr() -> None:
    state = SessionState(access_token="super-secret", super_app_token="also-secret")

    rendered = repr(state)

    assert "super-secret" not in rendered
    assert "also-secret" not in rendered


def test_unreadable_state_is_reported_as_session_data_error(tmp_path: Path) -> None:
    path = tmp_path / "session.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(SessionDataError):
        SessionStateStore(path).load()


def test_state_with_a_wrong_shape_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "session.json"
    path.write_text(json.dumps(["not", "an", "object"]), encoding="utf-8")

    with pytest.raises(SessionDataError):
        SessionStateStore(path).load()


def test_backoff_grows_with_each_attempt() -> None:
    delays = [backoff_delay(attempt) for attempt in range(1, 6)]

    assert delays == sorted(delays)
    assert delays[0] < delays[-1]


def test_backoff_is_capped() -> None:
    assert backoff_delay(99) <= MAX_BACKOFF_SECONDS


def test_backoff_never_returns_zero() -> None:
    assert backoff_delay(0) > 0


def test_challenge_is_blocking_until_its_backoff_expires() -> None:
    now = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)
    challenge = ChallengeState(url="https://id.vk.ru/not_robot_captcha", since=now, attempts=3)

    assert challenge.blocked_until > now
    assert challenge.is_blocking(now) is True
    assert challenge.is_blocking(challenge.blocked_until + timedelta(seconds=1)) is False


def test_recording_a_challenge_increments_attempts() -> None:
    state = SessionState()

    first = state.with_challenge("https://id.vk.ru/not_robot_captcha")
    second = first.with_challenge("https://id.vk.ru/not_robot_captcha")

    assert first.challenge is not None
    assert second.challenge is not None
    assert first.challenge.attempts == 1
    assert second.challenge.attempts == 2


def test_clearing_a_challenge_resets_the_backoff() -> None:
    state = SessionState().with_challenge("https://id.vk.ru/not_robot_captcha")

    assert state.cleared_challenge().challenge is None


def test_challenge_stores_its_own_jittered_delay() -> None:
    delays = {
        SessionState().with_challenge("https://id.vk.ru/x").challenge.delay_seconds
        for _ in range(40)
    }

    # A single deterministic value would mean the jitter never reaches the actual wait.
    assert len(delays) > 1


def test_stored_delay_drives_the_blocking_window() -> None:
    now = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)
    challenge = ChallengeState(url="https://id.vk.ru/x", since=now, attempts=1, delay_seconds=90.0)

    assert challenge.blocked_until == now + timedelta(seconds=90)
    assert challenge.is_blocking(now + timedelta(seconds=89)) is True
    assert challenge.is_blocking(now + timedelta(seconds=91)) is False


def test_blocking_window_is_stable_across_reads() -> None:
    challenge = SessionState().with_challenge("https://id.vk.ru/x").challenge

    assert challenge.blocked_until == challenge.blocked_until
