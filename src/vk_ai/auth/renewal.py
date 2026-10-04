from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, cast
from urllib.parse import urlparse

from vk_api.vk_api import cookies_to_list, set_cookies_from_list

from vk_ai.account.identity import parse_feed_identity
from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.auth.manager import read_cookie_records
from vk_ai.auth.session_state import SessionState
from vk_ai.exceptions import AuthenticationError, HumanActionRequiredError, SessionUnavailableError
from vk_ai.identity import DeviceIdentity
from vk_ai.profiles.manager import ProfilePaths
from vk_ai.web.client import VKWebClient

VK_WEB_TOKEN_URL = "https://login.vk.ru/?act=web_token"
VK_WEB_APP_ID = 6_287_487
KEEPALIVE_PATH = "/feed2.php"
AUTH_COOKIE_NAMES = frozenset({"remixsid", "remixsid6"})

CHALLENGE_MARKERS = ("need_captcha", "not_robot", "captcha_sid", "captcha_img")
CHALLENGE_URL_PATTERN = re.compile(
    r"https://id\.vk\.r[uy]/not_robot_captcha[^\"'\\\s]*",
)


def detect_challenge(body: str) -> str | None:
    """Return the challenge URL, an empty string for a URL-less challenge, or None."""
    lowered = body.casefold()
    if not any(marker in lowered for marker in CHALLENGE_MARKERS):
        return None
    found = CHALLENGE_URL_PATTERN.search(body)
    return found.group(0) if found else ""


def _auth_cookie_values(records: list[dict[str, Any]]) -> set[str]:
    return {
        str(record.get("value"))
        for record in records
        if record.get("name") in AUTH_COOKIE_NAMES and record.get("value")
    }


def _raise_if_challenged(body: str) -> None:
    challenge = detect_challenge(body)
    if challenge is not None:
        raise HumanActionRequiredError(
            "VK requires an interactive verification.",
            url=challenge or None,
        )


def _raise_if_unavailable(status_code: int) -> None:
    # An HTTP failure is not evidence that the saved session or token has expired.
    if status_code in {408, 429} or 500 <= status_code < 600:
        raise SessionUnavailableError("VK is temporarily unable to check or renew the session.")


def probe_session(
    paths: ProfilePaths,
    identity: DeviceIdentity,
    *,
    client_factory: Callable[..., Any] = VKWebClient,
) -> int | None:
    """Return the owner the session authenticates as, or None when it is logged out.

    Making the request is also what keeps the session alive, so this doubles as the
    keep-alive touch.
    """
    client = client_factory(paths.cookies, identity=identity)
    try:
        response = client.request("GET", KEEPALIVE_PATH)
        _raise_if_challenged(getattr(response, "text", "") or "")
        _raise_if_unavailable(response.status_code)
        if _is_logged_out_response(response):
            return None
        try:
            owner = parse_feed_identity(response)
        except AuthenticationError:
            return None
        _persist_rotated_cookies(paths, client)
        return owner
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()


def _is_logged_out_response(response: Any) -> bool:
    # A lapsed session may be bounced to the login page instead of answering with id 0.
    if response.status_code in {401, 403}:
        return True
    path = urlparse(str(getattr(response, "url", "") or "")).path.casefold()
    return path.startswith("/login") or path.startswith("/auth")


def _persist_rotated_cookies(paths: ProfilePaths, client: Any) -> None:
    """Keep a session cookie VK rotated during the keep-alive touch; dropping it ages the jar."""
    cookie_records = getattr(client, "cookie_records", None)
    if not callable(cookie_records):
        return
    current = cast(list[dict[str, Any]], cookie_records())
    stored = read_cookie_records(paths.cookies)
    if not _auth_cookie_values(current) or _auth_cookie_values(current) == _auth_cookie_values(
        stored
    ):
        return
    jar = SecureCookieConfig("saved-session", filename=str(paths.cookies))
    jar.cookies = current
    jar.save()


def renew_session(
    paths: ProfilePaths,
    identity: DeviceIdentity,
    state: SessionState,
    *,
    session_factory: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Trade the stored token for a fresh web session; empty result means it failed.

    VK does not document this exchange, so anything unexpected degrades to an empty
    result and lets the caller fall back to a new QR approval.
    """
    if state.access_token is None:
        return []
    if session_factory is None:
        from vk_ai.auth.cookie_login import VKLoginSession

        session_factory = VKLoginSession
    previous = read_cookie_records(paths.cookies)
    stale_values = _auth_cookie_values(previous)
    session = session_factory(identity=identity)
    try:
        # The expired cookies still authenticate the exchange itself, so they go in first.
        set_cookies_from_list(session.cookies, previous)
        response = session.post(
            VK_WEB_TOKEN_URL,
            data={
                "version": 1,
                "app_id": VK_WEB_APP_ID,
                "access_token": state.access_token,
                "device_id": identity.device_id,
            },
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://id.vk.ru",
                "Referer": "https://id.vk.ru/",
            },
        )
        _raise_if_challenged(getattr(response, "text", "") or "")
        _raise_if_unavailable(response.status_code)
        records = cast(list[dict[str, Any]], cookies_to_list(session.cookies))
        # Finding the cookie we put there ourselves is not evidence that VK renewed
        # anything: only a value VK did not have before proves the exchange worked.
        if not (_auth_cookie_values(records) - stale_values):
            return []
        return records
    finally:
        session.close()


__all__ = ["detect_challenge", "probe_session", "renew_session"]
