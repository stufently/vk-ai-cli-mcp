from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from vk_ai.auth.lifecycle import SESSION_STATE_FILENAME, SessionStage
from vk_ai.auth.manager import CookieAuthManager
from vk_ai.auth.qr_login import QrLoginResult
from vk_ai.auth.session_state import SessionState, SessionStateStore
from vk_ai.exceptions import ChallengeRequiredError, ReauthRequiredError
from vk_ai.profiles.manager import ProfileManager

COOKIES = [{"name": "remixsid", "value": "session-value", "domain": ".vk.ru", "path": "/"}]


class FakeQrLogin:
    def __init__(self, result: QrLoginResult) -> None:
        self.result = result
        self.identity_seen: Any = None

    def login(self, _handler: Any, _otp: Any) -> QrLoginResult:
        return self.result


def manager_for(tmp_path: Path, qr: FakeQrLogin) -> tuple[CookieAuthManager, ProfileManager]:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    return CookieAuthManager(profiles, qr_factory=lambda **_k: qr), profiles


def test_qr_login_persists_the_renewal_tokens(tmp_path: Path) -> None:
    qr = FakeQrLogin(
        QrLoginResult(
            cookies=COOKIES,
            owner_id=42,
            access_token="renewal-token",
            super_app_token="super-token",
        )
    )
    manager, profiles = manager_for(tmp_path, qr)

    manager.login_qr("personal", lambda _u, _s: None, lambda: "000000")

    directory = profiles.paths("personal").directory
    state = SessionStateStore(directory / SESSION_STATE_FILENAME).load()
    assert state.access_token == "renewal-token"
    assert state.super_app_token == "super-token"
    assert state.issued_at is not None


def test_qr_login_without_tokens_still_succeeds(tmp_path: Path) -> None:
    qr = FakeQrLogin(QrLoginResult(cookies=COOKIES, owner_id=42))
    manager, profiles = manager_for(tmp_path, qr)

    manager.login_qr("personal", lambda _u, _s: None, lambda: "000000")

    directory = profiles.paths("personal").directory
    assert SessionStateStore(directory / SESSION_STATE_FILENAME).load().access_token is None


def test_qr_login_clears_a_previous_challenge(tmp_path: Path) -> None:
    qr = FakeQrLogin(QrLoginResult(cookies=COOKIES, owner_id=42, access_token="t"))
    manager, profiles = manager_for(tmp_path, qr)
    store = SessionStateStore(profiles.paths("personal").directory / SESSION_STATE_FILENAME)
    store.save(SessionState().with_challenge("https://id.vk.ru/not_robot_captcha"))

    manager.login_qr("personal", lambda _u, _s: None, lambda: "000000")

    assert store.load().challenge is None


def test_qr_login_uses_the_profile_device_identity(tmp_path: Path) -> None:
    seen: list[Any] = []
    qr = FakeQrLogin(QrLoginResult(cookies=COOKIES, owner_id=42))
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")

    def factory(**kwargs: Any) -> FakeQrLogin:
        seen.append(kwargs.get("identity"))
        return qr

    CookieAuthManager(profiles, qr_factory=factory).login_qr(
        "personal", lambda _u, _s: None, lambda: "000000"
    )

    assert seen == [profiles.get("personal").device]


def test_clearing_a_profile_also_drops_the_renewal_tokens(tmp_path: Path) -> None:
    qr = FakeQrLogin(QrLoginResult(cookies=COOKIES, owner_id=42, access_token="renewal-token"))
    manager, profiles = manager_for(tmp_path, qr)
    manager.login_qr("personal", lambda _u, _s: None, lambda: "000000")

    manager.clear("personal")

    directory = profiles.paths("personal").directory
    assert not (directory / SESSION_STATE_FILENAME).exists()


def test_ensure_reports_a_live_session(tmp_path: Path) -> None:
    qr = FakeQrLogin(QrLoginResult(cookies=COOKIES, owner_id=42))
    manager, _ = manager_for(tmp_path, qr)
    manager.login_qr("personal", lambda _u, _s: None, lambda: "000000")

    outcome = manager.ensure("personal", prober=lambda *_a, **_k: 42)

    assert outcome.stage is SessionStage.LIVE


def test_ensure_asks_for_reauth_when_nothing_can_be_renewed(tmp_path: Path) -> None:
    qr = FakeQrLogin(QrLoginResult(cookies=COOKIES, owner_id=42))
    manager, _ = manager_for(tmp_path, qr)
    manager.login_qr("personal", lambda _u, _s: None, lambda: "000000")

    with pytest.raises(ReauthRequiredError):
        manager.ensure("personal", prober=lambda *_a, **_k: None)


def test_ensure_refuses_a_retry_while_a_challenge_is_pending(tmp_path: Path) -> None:
    qr = FakeQrLogin(QrLoginResult(cookies=COOKIES, owner_id=42))
    manager, profiles = manager_for(tmp_path, qr)
    manager.login_qr("personal", lambda _u, _s: None, lambda: "000000")
    store = SessionStateStore(profiles.paths("personal").directory / SESSION_STATE_FILENAME)
    store.save(store.load().with_challenge("https://id.vk.ru/not_robot_captcha"))

    def forbidden(*_args: Any, **_kwargs: Any) -> int | None:
        raise AssertionError("VK must not be contacted while a challenge is pending")

    with pytest.raises(ChallengeRequiredError):
        manager.ensure("personal", prober=forbidden)


def test_password_login_drops_renewal_material_from_the_previous_account(
    tmp_path: Path,
) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    store = SessionStateStore(profiles.paths("personal").directory / SESSION_STATE_FILENAME)
    store.save(SessionState(access_token="token-of-a-previous-session"))

    class FakeApi:
        token = None

        def auth(self, **_kwargs: Any) -> None:
            return None

    manager = CookieAuthManager(
        profiles, api_factory=lambda **_k: FakeApi(), owner_reader=lambda _api: 1
    )
    manager.login(
        "personal",
        "owner@example.test",
        SecretStr("secret"),
        lambda: "000000",
        lambda _u, _i, _c: "answer",
    )

    assert store.load().access_token is None


def test_importing_cookies_drops_renewal_material_from_the_previous_account(
    tmp_path: Path,
) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    store = SessionStateStore(profiles.paths("personal").directory / SESSION_STATE_FILENAME)
    store.save(SessionState(access_token="token-of-a-previous-session"))
    export = tmp_path / "export.json"
    export.write_text(
        json.dumps([{"name": "remixsid", "value": "imported", "domain": ".vk.com", "path": "/"}]),
        encoding="utf-8",
    )

    CookieAuthManager(profiles).import_cookies("personal", export)

    assert store.load().access_token is None
