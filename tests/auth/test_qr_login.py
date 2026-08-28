from __future__ import annotations

from http.cookiejar import Cookie
from typing import Any

import pytest
from requests.cookies import create_cookie

from vk_ai.auth.qr_login import QrWebLogin
from vk_ai.exceptions import AuthenticationError, HumanActionRequiredError, UnsafeRedirectError


class FakeCredentials:
    api_version = "5.258"
    app_id = "first-party-web-app"
    anonymous_token = "anonymous-token"
    uuid = "abcdef"


class FakeResponse:
    def __init__(self, payload: object, *, url: str = "https://vk.ru/") -> None:
        self.payload = payload
        self.url = url
        self.status_code = 200

    def json(self) -> object:
        return self.payload


class FakeSession:
    def __init__(
        self,
        checks: list[dict[str, Any]],
        *,
        next_step_url: str = "https://vk.ru/login?act=done",
        include_auth_cookie: bool = True,
        api_error: dict[str, Any] | None = None,
    ) -> None:
        self.checks = checks
        self.next_step_url = next_step_url
        self.api_error = api_error
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.gets: list[str] = []
        self.closed = False
        self.cookies: list[Cookie] = []
        if include_auth_cookie:
            self.cookies.append(
                create_cookie("remixsid", "private-session", domain=".vk.ru", path="/")
            )

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.posts.append((url, kwargs))
        if url.endswith("/auth.getAuthCode"):
            if self.api_error is not None:
                return FakeResponse({"error": self.api_error})
            return FakeResponse(
                {
                    "response": {
                        "auth_url": "vk://qr-authorize/private-code",
                        "auth_hash": "private-hash",
                        "expires_in": 120,
                    }
                }
            )
        if url.endswith("/auth.checkAuthCode"):
            return FakeResponse({"response": self.checks.pop(0)})
        if url.endswith("/auth.validateAuthCode"):
            return FakeResponse({"response": {"status": 0}})
        if "connect_code_auth" in url:
            return FakeResponse(
                {
                    "type": "okay",
                    "data": {
                        "next_step_url": self.next_step_url,
                        "access_token": "temporary-connect-token",
                    },
                }
            )
        if "web_token" in url:
            return FakeResponse({"type": "okay", "data": {"user_id": 777}})
        raise AssertionError(f"Unexpected POST URL: {url}")

    def get(self, url: str, **_kwargs: Any) -> FakeResponse:
        self.gets.append(url)
        if url.endswith("feed2.php"):
            return FakeResponse({"user": {"id": 777}}, url=url)
        return FakeResponse("ok", url=url)

    def close(self) -> None:
        self.closed = True


def build_flow(session: FakeSession, sleeps: list[float] | None = None) -> QrWebLogin:
    return QrWebLogin(
        session_factory=lambda: session,
        credentials_factory=lambda _session: FakeCredentials(),
        time_fn=lambda: 0.0,
        sleep_fn=(sleeps.append if sleeps is not None else lambda _seconds: None),
    )


def test_qr_login_waits_for_approval_handles_otp_and_returns_web_cookies() -> None:
    session = FakeSession(
        [
            {"status": 0},
            {"status": 5},
            {"status": 2, "super_app_token": "private-super-token"},
        ]
    )
    sleeps: list[float] = []
    challenges: list[tuple[str, int]] = []
    otp_calls = 0

    def otp_provider() -> str:
        nonlocal otp_calls
        otp_calls += 1
        return "123456"

    result = build_flow(session, sleeps).login(
        lambda url, expires: challenges.append((url, expires)),
        otp_provider,
    )

    assert result.owner_id == 777
    assert result.cookies[0]["name"] == "remixsid"
    assert challenges == [("vk://qr-authorize/private-code", 120)]
    assert sleeps == [2.0]
    assert otp_calls == 1
    validate_post = next(item for item in session.posts if item[0].endswith("validateAuthCode"))
    assert validate_post[1]["data"]["validation_code"] == "123456"
    assert "private-super-token" not in repr(result)
    assert session.closed is True


@pytest.mark.parametrize(
    "next_step_url",
    [
        "https://evil.example/steal-session",
        "https://vk.ru:8443/login?act=done",
        "https://attacker@vk.ru/login?act=done",
    ],
)
def test_qr_login_rejects_unsafe_final_redirect(next_step_url: str) -> None:
    session = FakeSession(
        [{"status": 2, "super_app_token": "private-super-token"}],
        next_step_url=next_step_url,
    )

    with pytest.raises(UnsafeRedirectError, match="unsafe"):
        build_flow(session).login(lambda _url, _expires: None, lambda: "123456")

    assert session.closed is True
    assert next_step_url not in session.gets


def test_qr_login_requires_a_web_auth_cookie_after_approval() -> None:
    session = FakeSession(
        [{"status": 2, "super_app_token": "private-super-token"}],
        include_auth_cookie=False,
    )

    with pytest.raises(AuthenticationError, match="did not create a web session"):
        build_flow(session).login(lambda _url, _expires: None, lambda: "123456")

    assert any("web_token" in url for url, _kwargs in session.posts)


def test_qr_login_redacts_captcha_api_response() -> None:
    session = FakeSession(
        [],
        api_error={
            "error_code": 14,
            "error_type": "need_captcha",
            "captcha_sid": "private-captcha-secret",
        },
    )

    with pytest.raises(HumanActionRequiredError, match="CAPTCHA") as captured:
        build_flow(session).login(lambda _url, _expires: None, lambda: "123456")

    assert "private-captcha-secret" not in str(captured.value)
