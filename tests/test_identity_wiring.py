from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

from vk_ai.auth.cookie_login import PinnedWebLoginCredentials, build_web_login_url
from vk_ai.http_transport import BrowserLikeSession
from vk_ai.identity import generate_device_identity


def test_transport_uses_the_profile_identity_instead_of_module_constants() -> None:
    identity = generate_device_identity()

    session = BrowserLikeSession(identity=identity)

    assert session.impersonate == identity.impersonate
    assert session.headers["User-Agent"] == identity.user_agent
    assert session.headers["Accept-Language"] == identity.accept_language
    session.close()


def test_transport_pins_an_exact_browser_version_by_default() -> None:
    session = BrowserLikeSession()

    assert session.impersonate != "chrome"
    session.close()


def test_transport_sets_the_device_screen_cookie_vk_expects() -> None:
    identity = generate_device_identity()

    session = BrowserLikeSession(identity=identity)

    assert session.cookies.get("remixmdevice", domain=".vk.ru") == identity.screen
    session.close()


def test_login_url_reuses_the_profile_uuid_across_calls() -> None:
    identity = generate_device_identity()

    first = parse_qs(urlparse(build_web_login_url(identity)).query)
    second = parse_qs(urlparse(build_web_login_url(identity)).query)

    assert first["uuid"] == [identity.uuid]
    assert first["uuid"] == second["uuid"]


def test_login_url_without_an_identity_still_produces_a_uuid() -> None:
    query = parse_qs(urlparse(build_web_login_url()).query)

    assert query["uuid"][0]


class StubSession:
    """Stands in for the HTTP session WebLoginCredentials would otherwise fetch through."""

    def __init__(self) -> None:
        self.cookies: Any = None

    def get(self, url: str, **kwargs: Any) -> Any:
        raise AssertionError("credentials must not be re-fetched in this test")


def test_pinned_credentials_report_the_profile_device_id_and_uuid() -> None:
    identity = generate_device_identity()
    credentials = object.__new__(PinnedWebLoginCredentials)
    credentials._config = {  # type: ignore[attr-defined]
        "auth": {
            "host_app_id": "app",
            "access_token": "token",
            "anonymous_token": "anonymous",
        },
        "data": {"uuid": "throwaway"},
    }
    credentials.sid = ""
    credentials.can_skip_password = False
    credentials.api_version = "5.207"
    credentials.bind(identity)

    assert credentials.device_id == identity.device_id
    assert credentials.uuid == identity.uuid


def test_pinned_credentials_fall_back_to_the_server_uuid_when_unbound() -> None:
    credentials = object.__new__(PinnedWebLoginCredentials)
    credentials._config = {"data": {"uuid": "server-uuid"}}  # type: ignore[attr-defined]
    credentials._identity = None  # type: ignore[attr-defined]

    assert credentials.uuid == "server-uuid"
