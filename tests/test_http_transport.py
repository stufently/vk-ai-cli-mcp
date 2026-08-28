from __future__ import annotations

from http.cookiejar import Cookie
from typing import Any

import pytest
import requests
from curl_cffi.requests import Session as CurlSession
from curl_cffi.requests.exceptions import RequestException

from vk_ai.config import ProxySettings
from vk_ai.http_transport import (
    REQUEST_TIMEOUT_SECONDS,
    SAFE_GET_RETRY_COUNT,
    BrowserLikeSession,
)


def cookie() -> Cookie:
    return Cookie(
        version=0,
        name="remixsid",
        value="secret",
        port=None,
        port_specified=False,
        domain=".vk.ru",
        domain_specified=True,
        domain_initial_dot=True,
        path="/",
        path_specified=True,
        secure=True,
        expires=None,
        discard=True,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": None},
        rfc2109=False,
    )


def test_browser_like_session_exposes_vk_api_compatible_cookie_jar() -> None:
    session = BrowserLikeSession()
    value = cookie()

    session.cookies.set_cookie(value)

    assert list(session.cookies) == [value]
    assert session.cookies.get("remixsid", domain=".vk.ru") == "secret"
    session.close()


def test_browser_like_session_configures_one_authenticated_proxy() -> None:
    session = BrowserLikeSession(
        proxy=ProxySettings(
            url="socks5h://proxy.example:1080",
            username="proxy-user",
            password="proxy-password",
        )
    )

    assert session.proxy_configured is True
    assert session._session.proxies == {"all": "socks5h://proxy.example:1080"}
    assert session._session.proxy_auth == ("proxy-user", "proxy-password")
    session.close()


def test_browser_like_session_reads_proxy_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VK_AI_PROXY_URL", "http://proxy.example:3128")

    session = BrowserLikeSession()

    assert session.proxy_configured is True
    assert session._session.proxies == {"all": "http://proxy.example:3128"}
    assert session._session.proxy_auth is None
    session.close()


def test_browser_like_session_applies_default_timeout_and_preserves_explicit_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, object]] = []

    def fake_request(
        _session: CurlSession,
        method: str,
        _url: str,
        **kwargs: Any,
    ) -> object:
        calls.append((method, kwargs["timeout"]))
        return object()

    monkeypatch.setattr(CurlSession, "request", fake_request)
    session = BrowserLikeSession()

    session.post("https://vk.ru/action")
    session.post("https://vk.ru/action", timeout=5)

    assert calls == [("POST", REQUEST_TIMEOUT_SECONDS), ("POST", 5)]
    session.close()


def test_browser_like_session_accepts_requests_style_positional_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_request(
        _session: CurlSession,
        method: str,
        _url: str,
        **kwargs: Any,
    ) -> object:
        calls.append((method, kwargs))
        return object()

    monkeypatch.setattr(CurlSession, "request", fake_request)
    session = BrowserLikeSession()

    session.get("https://vk.ru/", {"from": "vk_api"})
    session.post("https://vk.ru/login", {"email": "owner"})

    assert calls[0][0] == "GET"
    assert calls[0][1]["params"] == {"from": "vk_api"}
    assert calls[1][0] == "POST"
    assert calls[1][1]["data"] == {"email": "owner"}
    session.close()


def test_browser_like_session_retries_only_safe_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def failing_request(
        _session: CurlSession,
        _method: str,
        _url: str,
        **_kwargs: Any,
    ) -> object:
        nonlocal calls
        calls += 1
        raise RequestException("network failure")

    monkeypatch.setattr(CurlSession, "request", failing_request)
    monkeypatch.setattr("vk_ai.http_transport.time.sleep", lambda _seconds: None)
    session = BrowserLikeSession()

    with pytest.raises(requests.RequestException, match="transport request failed"):
        session.get("https://vk.ru/")

    assert calls == SAFE_GET_RETRY_COUNT + 1
    session.close()


def test_browser_like_session_never_retries_post(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def failing_request(
        _session: CurlSession,
        _method: str,
        _url: str,
        **_kwargs: Any,
    ) -> object:
        nonlocal calls
        calls += 1
        raise RequestException("network failure")

    monkeypatch.setattr(CurlSession, "request", failing_request)
    session = BrowserLikeSession()

    with pytest.raises(requests.RequestException, match="transport request failed"):
        session.post("https://vk.ru/action", {"write": "once"})

    assert calls == 1
    session.close()
