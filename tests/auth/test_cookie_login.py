from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
import requests
from pydantic import SecretStr

from vk_ai.auth.cookie_login import (
    REQUEST_TIMEOUT_SECONDS,
    CookieOnlyVkApi,
    TimeoutSession,
    build_cookie_api,
)
from vk_ai.auth.manager import CookieAuthManager
from vk_ai.auth.models import AuthState
from vk_ai.exceptions import ProfileLockedError, RateLimitedError, SessionDataError
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.manager import ProfileManager


def test_cookie_only_adapter_disables_token_stage() -> None:
    api = object.__new__(CookieOnlyVkApi)
    api.__dict__["token"] = {"access_token": "unexpected"}

    api._api_login()

    assert api.token is None


def test_real_auth_dispatch_reaches_only_cookie_token_noop(tmp_path: Path) -> None:
    api = CookieOnlyVkApi(
        login="compatibility-test",
        password="unused",
        config_filename=str(tmp_path / "cookies.json"),
    )
    api.check_sid = lambda: True
    api._pass_security_check = lambda: None
    api._check_token = lambda: False

    api.auth()

    assert api.token is None


def test_timeout_session_applies_default_and_preserves_explicit_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timeouts: list[object] = []

    def fake_request(
        _session: requests.Session,
        _method: str | bytes,
        _url: str | bytes,
        **kwargs: Any,
    ) -> requests.Response:
        timeouts.append(kwargs["timeout"])
        return cast(requests.Response, object())

    monkeypatch.setattr(requests.Session, "request", fake_request)
    session = TimeoutSession()

    session.get("https://vk.ru/")
    session.get("https://vk.ru/", timeout=5)

    assert timeouts == [REQUEST_TIMEOUT_SECONDS, 5]


def test_cookie_api_uses_timeout_session(tmp_path: Path) -> None:
    api = build_cookie_api(
        login="timeout-test",
        password=None,
        cookie_file=str(tmp_path / "cookies.json"),
    )

    assert isinstance(api.http, TimeoutSession)


class FakeApi:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.token = None
        self.auth_calls = 0
        self.authenticated = True
        self.otp_result: tuple[str, bool] | None = None
        self.captcha_result: object = None

    def auth(self, *, reauth: bool = False) -> None:
        self.auth_calls += 1
        assert reauth is False
        auth_handler = self.kwargs.get("auth_handler")
        captcha_handler = self.kwargs.get("captcha_handler")
        if callable(auth_handler):
            self.otp_result = auth_handler()
        if callable(captcha_handler):
            self.captcha_result = captcha_handler(FakeCaptcha())

    def check_sid(self) -> bool:
        return self.authenticated


class FakeCaptcha:
    def get_url(self) -> str:
        return "https://vk.ru/captcha.php?id=test"

    def try_again(self, key: str) -> str:
        return f"accepted:{key}"


def test_login_runs_once_without_persisting_an_unrequested_login_hint(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    instances: list[FakeApi] = []

    def factory(**kwargs: object) -> FakeApi:
        instance = FakeApi(**kwargs)
        instances.append(instance)
        return instance

    manager = CookieAuthManager(profiles, api_factory=factory)  # type: ignore[arg-type]

    status = manager.login(
        "owner",
        "owner@example.test",
        SecretStr("private-password"),
        lambda: "123456",
        lambda _url: "captcha",
    )

    assert status.state is AuthState.AUTHENTICATED
    assert len(instances) == 1
    assert instances[0].auth_calls == 1
    assert instances[0].token is None
    assert instances[0].otp_result == ("123456", True)
    assert instances[0].captcha_result == "accepted:captcha"
    assert profiles.get("owner").login_hint is None


def test_login_updates_a_hint_that_the_user_chose_to_store(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner", login_hint="old@example.test")
    manager = CookieAuthManager(
        profiles,
        api_factory=lambda **kwargs: FakeApi(**kwargs),  # type: ignore[arg-type]
    )

    manager.login(
        "owner",
        "new@example.test",
        SecretStr("private-password"),
        lambda: "123456",
        lambda _url: "captcha",
    )

    assert profiles.get("owner").login_hint == "new@example.test"


def test_flood_control_is_not_retried(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    calls = 0

    class FloodApi(FakeApi):
        def auth(self, *, reauth: bool = False) -> None:
            nonlocal calls
            calls += 1
            raise RuntimeError("Flood control: too many requests")

    manager = CookieAuthManager(
        profiles,
        api_factory=lambda **kwargs: FloodApi(**kwargs),  # type: ignore[arg-type]
    )

    with pytest.raises(RateLimitedError, match="rate-limited"):
        manager.login(
            "owner",
            "login",
            SecretStr("password"),
            lambda: "123456",
            lambda _url: "captcha",
        )

    assert calls == 1


@pytest.mark.parametrize(
    ("authenticated", "expected"),
    [(True, AuthState.AUTHENTICATED), (False, AuthState.LOGGED_OUT)],
)
def test_status_uses_saved_cookies_without_a_password(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    authenticated: bool,
    expected: AuthState,
) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner", login_hint="owner@example.test")
    profiles.paths("owner").cookies.write_text('{"cookies": []}', encoding="utf-8")
    instances: list[FakeApi] = []

    def factory(**kwargs: object) -> FakeApi:
        instance = FakeApi(**kwargs)
        instance.authenticated = authenticated
        instances.append(instance)
        return instance

    monkeypatch.setattr("vk_ai.auth.manager.restore_saved_cookies", lambda _api: None)
    manager = CookieAuthManager(profiles, api_factory=factory)  # type: ignore[arg-type]

    status = manager.status("owner")

    assert status.state is expected
    assert instances[0].kwargs["password"] is None
    assert instances[0].auth_calls == 0


def test_clear_removes_only_local_cookie_file(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    cookie_file = profiles.paths("owner").cookies
    cookie_file.write_text("{}", encoding="utf-8")

    CookieAuthManager(profiles).clear("owner")

    assert not cookie_file.exists()
    assert profiles.paths("owner").metadata.exists()


def test_status_preserves_invalid_session_data_error(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    profiles.paths("owner").cookies.write_text("not-json", encoding="utf-8")
    manager = CookieAuthManager(profiles)

    with pytest.raises(SessionDataError, match="unreadable"):
        manager.status("owner")


def test_status_preserves_profile_lock_error(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    profiles.paths("owner").cookies.write_text('{"cookies": []}', encoding="utf-8")
    manager = CookieAuthManager(profiles)

    with profile_lock(profiles.paths("owner").lock), pytest.raises(ProfileLockedError):
        manager.status("owner")
