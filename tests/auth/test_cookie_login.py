from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from curl_cffi.requests import Session as CurlSession
from pydantic import SecretStr

from vk_ai.auth.cookie_login import (
    CURRENT_WEB_LOGIN_URL,
    LEGACY_WEB_LOGIN_URL,
    VK_ID_MOBILE_WEB_APP_ID,
    VK_ID_SDK_VERSION,
    VK_ROOT_URL,
    CookieOnlyVkApi,
    VKLoginSession,
    build_cookie_api,
    build_web_login_url,
)
from vk_ai.auth.manager import CookieAuthManager, captcha_challenge_url
from vk_ai.auth.models import AuthState
from vk_ai.auth.qr_login import QrLoginResult
from vk_ai.exceptions import (
    IdentityMismatchError,
    ProfileLockedError,
    RateLimitedError,
    SessionDataError,
)
from vk_ai.http_transport import BrowserLikeSession
from vk_ai.identity import PINNED_IMPERSONATE, generate_device_identity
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


def test_web_login_url_uses_current_first_party_bootstrap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = generate_device_identity()

    parsed = urlparse(build_web_login_url(identity))
    query = parse_qs(parsed.query)

    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == CURRENT_WEB_LOGIN_URL
    assert query == {
        "app_id": [str(VK_ID_MOBILE_WEB_APP_ID)],
        "uuid": [identity.uuid],
        "v": [VK_ID_SDK_VERSION],
        "sdk_type": ["vkid"],
        "response_type": ["silent_token"],
        "redirect_uri": ["https://m.vk.ru/login?vkid_auth_type=sign_in"],
        "is_redesigned": ["1"],
    }


def test_cookie_api_uses_browser_like_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VK_AI_PROXY_URL", "http://proxy.example:8080")
    monkeypatch.setenv("VK_AI_PROXY_USERNAME", "proxy-user")
    monkeypatch.setenv("VK_AI_PROXY_PASSWORD", "proxy-password")
    api = build_cookie_api(
        login="timeout-test",
        password=None,
        cookie_file=str(tmp_path / "cookies.json"),
    )

    assert isinstance(api.http, BrowserLikeSession)
    assert isinstance(api.http, VKLoginSession)
    assert api.http.impersonate == PINNED_IMPERSONATE
    assert api.http.proxy_configured is True
    assert api.http._session.proxies == {"all": "http://proxy.example:8080"}
    assert api.http._session.proxy_auth == ("proxy-user", "proxy-password")


def test_browser_like_login_session_rewrites_legacy_bootstrap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests_seen: list[tuple[str, str, dict[str, Any]]] = []

    def fake_request(
        _session: CurlSession,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> object:
        requests_seen.append((method, url, kwargs))
        return object()

    monkeypatch.setattr(CurlSession, "request", fake_request)
    monkeypatch.setattr(
        "vk_ai.auth.cookie_login.build_web_login_url",
        lambda _identity=None: f"{CURRENT_WEB_LOGIN_URL}?test=1",
    )
    session = VKLoginSession()

    session.get(LEGACY_WEB_LOGIN_URL)
    session.get(VK_ROOT_URL)

    assert requests_seen[0][:2] == ("GET", f"{CURRENT_WEB_LOGIN_URL}?test=1")
    assert requests_seen[1][2]["allow_redirects"] is False
    session.close()


def test_standalone_captcha_challenge_gets_a_same_origin_redirect() -> None:
    original = "https://id.vk.ru/not_robot_captcha?session_token=secret&blank=1"

    result = captcha_challenge_url(original)
    query = parse_qs(urlparse(result).query)

    assert query["session_token"] == ["secret"]
    assert query["redirect"] == ["https://id.vk.ru/blank.html"]


def test_unrelated_captcha_url_is_not_modified() -> None:
    original = "https://vk.ru/captcha.php?sid=123"

    assert captcha_challenge_url(original) == original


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
        assert reauth is True
        auth_handler = self.kwargs.get("auth_handler")
        captcha_handler = self.kwargs.get("captcha_handler")
        if callable(auth_handler):
            self.otp_result = auth_handler()
        if callable(captcha_handler):
            self.captcha_result = captcha_handler(FakeCaptcha())

    def check_sid(self) -> bool:
        return self.authenticated


class FakeCaptcha:
    redirect_uri = None

    def get_url(self) -> str:
        return "https://vk.ru/captcha.php?id=test"

    def get_image(self) -> bytes:
        return b"captcha-image"

    def try_again(
        self,
        key: str | None = None,
        success_token: str | None = None,
    ) -> str:
        return f"accepted:{success_token or key}"


class FakeRedirectCaptcha(FakeCaptcha):
    redirect_uri = "https://id.vk.ru/not_robot_captcha?session_token=secret&blank=1"

    def get_image(self) -> bytes:
        raise requests.RequestException("modern challenge has no image")


def test_login_runs_once_without_persisting_an_unrequested_login_hint(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    instances: list[FakeApi] = []

    def factory(**kwargs: object) -> FakeApi:
        instance = FakeApi(**kwargs)
        instances.append(instance)
        return instance

    manager = CookieAuthManager(
        profiles,
        api_factory=factory,  # type: ignore[arg-type]
        owner_reader=lambda _api: 1,
    )

    status = manager.login(
        "owner",
        "owner@example.test",
        SecretStr("private-password"),
        lambda: "123456",
        lambda _url, _image, _challenge_url: "captcha",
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
        owner_reader=lambda _api: 1,
    )

    manager.login(
        "owner",
        "new@example.test",
        SecretStr("private-password"),
        lambda: "123456",
        lambda _url, _image, _challenge_url: "captcha",
    )

    assert profiles.get("owner").login_hint == "new@example.test"


def test_login_accepts_final_redirect_url_from_modern_captcha(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    instances: list[FakeApi] = []
    challenge_urls: list[str | None] = []

    class RedirectApi(FakeApi):
        def auth(self, *, reauth: bool = False) -> None:
            captcha_handler = self.kwargs["captcha_handler"]
            self.captcha_result = captcha_handler(FakeRedirectCaptcha())

    def factory(**kwargs: object) -> RedirectApi:
        instance = RedirectApi(**kwargs)
        instances.append(instance)
        return instance

    manager = CookieAuthManager(
        profiles,
        api_factory=factory,  # type: ignore[arg-type]
        owner_reader=lambda _api: 1,
    )

    manager.login(
        "owner",
        "owner@example.test",
        SecretStr("private-password"),
        lambda: "123456",
        lambda _url, image, challenge_url: (
            challenge_urls.append(challenge_url)
            or "https://id.vk.ru/blank.html?success_token=accepted-token"
        ),
    )

    assert instances[0].captcha_result == "accepted:accepted-token"
    assert challenge_urls[0] is not None
    assert "redirect=" in challenge_urls[0]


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
        owner_reader=lambda _api: 1,
    )

    with pytest.raises(RateLimitedError, match="rate-limited"):
        manager.login(
            "owner",
            "login",
            SecretStr("password"),
            lambda: "123456",
            lambda _url, _image, _challenge_url: "captcha",
        )

    assert calls == 1


def test_password_bruteforce_is_reported_as_rate_limiting(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")

    class BruteForceApi(FakeApi):
        def auth(self, *, reauth: bool = False) -> None:
            raise RuntimeError("[password_bruteforce] Wait before trying again")

    manager = CookieAuthManager(
        profiles,
        api_factory=lambda **kwargs: BruteForceApi(**kwargs),  # type: ignore[arg-type]
        owner_reader=lambda _api: 1,
    )

    with pytest.raises(RateLimitedError, match="rate-limited"):
        manager.login(
            "owner",
            "login",
            SecretStr("password"),
            lambda: "123456",
            lambda _url, _image, _challenge_url: "captcha",
        )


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
    manager = CookieAuthManager(
        profiles,
        api_factory=factory,  # type: ignore[arg-type]
        owner_reader=lambda _api: 1,
    )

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


def test_qr_login_persists_verified_cookies_and_owner_id(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")

    class FakeQrLogin:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def login(self, challenge_handler: Any, otp_provider: Any) -> QrLoginResult:
            del challenge_handler, otp_provider
            return QrLoginResult(
                cookies=[{"name": "remixsid", "value": "private-session"}],
                owner_id=777,
            )

    manager = CookieAuthManager(
        profiles,
        qr_factory=FakeQrLogin,  # type: ignore[arg-type]
    )

    status = manager.login_qr("owner", lambda _url, _expires: None, lambda: "123456")

    assert status.state is AuthState.AUTHENTICATED
    assert profiles.get("owner").owner_id == 777
    assert '"private-session"' in profiles.paths("owner").cookies.read_text(encoding="utf-8")


def test_qr_login_refuses_to_replace_session_with_a_different_account(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profile = profiles.create("owner")
    profiles.save(profile.model_copy(update={"owner_id": 123}))
    cookie_file = profiles.paths("owner").cookies
    cookie_file.write_text('{"cookies": [{"name": "old"}]}', encoding="utf-8")

    class FakeQrLogin:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def login(self, challenge_handler: Any, otp_provider: Any) -> QrLoginResult:
            del challenge_handler, otp_provider
            return QrLoginResult(
                cookies=[{"name": "remixsid", "value": "new-session"}],
                owner_id=456,
            )

    manager = CookieAuthManager(
        profiles,
        qr_factory=FakeQrLogin,  # type: ignore[arg-type]
    )

    with pytest.raises(IdentityMismatchError, match="different VK account"):
        manager.login_qr("owner", lambda _url, _expires: None, lambda: "123456")

    assert "new-session" not in cookie_file.read_text(encoding="utf-8")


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
