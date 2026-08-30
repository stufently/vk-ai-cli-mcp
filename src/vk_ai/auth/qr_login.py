from __future__ import annotations

import base64
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Never, Protocol, cast
from urllib.parse import urljoin, urlsplit

from vk_api.credentials import WebLoginCredentials
from vk_api.vk_api import cookies_to_list

from vk_ai.auth.cookie_login import VKLoginSession
from vk_ai.exceptions import (
    AuthenticationError,
    HumanActionRequiredError,
    RateLimitedError,
    UnsafeRedirectError,
    VKAIError,
)
from vk_ai.identity import DeviceIdentity, generate_device_identity

VK_API_BASE = "https://api.vk.ru/method"
VK_CONNECT_CODE_URL = "https://login.vk.ru/?act=connect_code_auth"
VK_WEB_TOKEN_URL = "https://login.vk.ru/?act=web_token"
VK_FEED_IDENTITY_URL = "https://vk.ru/feed2.php"
VK_WEB_APP_ID = 6_287_487
DEFAULT_QR_LIFETIME_SECONDS = 180
MAX_QR_LIFETIME_SECONDS = 600
QR_POLL_INTERVAL_SECONDS = 2.0
MAX_QR_OTP_ATTEMPTS = 3
ALLOWED_NEXT_STEP_HOSTS = frozenset(
    {
        "id.vk.ru",
        "login.vk.ru",
        "m.vk.ru",
        "vk.ru",
        "www.vk.ru",
    }
)
AUTH_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded",
    "Origin": "https://id.vk.ru",
    "Referer": "https://id.vk.ru/",
}


class CredentialsLike(Protocol):
    api_version: str
    app_id: str
    anonymous_token: str
    uuid: str


class SessionLike(Protocol):
    cookies: Any

    def get(self, url: str, **kwargs: Any) -> Any: ...

    def post(self, url: str, **kwargs: Any) -> Any: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class QrChallenge:
    url: str = field(repr=False)
    auth_hash: str = field(repr=False)
    expires_at: float
    credentials: CredentialsLike = field(repr=False)


@dataclass(frozen=True, slots=True)
class QrLoginResult:
    cookies: list[dict[str, Any]] = field(repr=False)
    owner_id: int
    access_token: str | None = field(default=None, repr=False)
    super_app_token: str | None = field(default=None, repr=False)


class QrWebLogin:
    """Obtain a VK web cookie session through mobile-app QR approval."""

    def __init__(
        self,
        *,
        session_factory: Callable[..., SessionLike] = VKLoginSession,
        credentials_factory: Callable[[Any], CredentialsLike] = WebLoginCredentials,
        time_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
        identity: DeviceIdentity | None = None,
    ) -> None:
        self._identity = identity if identity is not None else generate_device_identity()
        self._session_factory = session_factory
        self._credentials_factory = credentials_factory
        self._time = time_fn
        self._sleep = sleep_fn

    def login(
        self,
        challenge_handler: Callable[[str, int], None],
        otp_provider: Callable[[], str],
    ) -> QrLoginResult:
        session = self._build_session()
        try:
            try:
                challenge = self._start(session)
                remaining = max(1, math.ceil(challenge.expires_at - self._time()))
                challenge_handler(challenge.url, remaining)
                approved = self._wait_for_approval(session, challenge, otp_provider)
                connected = self._connect_web_session(session, challenge.credentials, approved)
                approved = {**approved, **connected}
                identity_response = session.get(VK_FEED_IDENTITY_URL)
                from vk_ai.account.identity import parse_feed_identity

                owner_id = parse_feed_identity(identity_response)
                records = cast(list[dict[str, Any]], cookies_to_list(session.cookies))
                if not _has_auth_cookie(records):
                    raise AuthenticationError(
                        "VK approved QR login but did not create a web session."
                    )
                return QrLoginResult(
                    cookies=records,
                    owner_id=owner_id,
                    access_token=_optional_token(approved.get("access_token")),
                    super_app_token=_optional_token(approved.get("super_app_token")),
                )
            except VKAIError:
                raise
            except Exception as exc:
                self._raise_safe_flow_error(exc)
        finally:
            session.close()

    def _build_session(self) -> SessionLike:
        try:
            return self._session_factory(identity=self._identity)
        except TypeError:
            return self._session_factory()

    def _start(self, session: SessionLike) -> QrChallenge:
        credentials = self._credentials_factory(session)
        response = self._api_method(
            session,
            credentials,
            "auth.getAuthCode",
            {
                "device_name": self._identity.device_name,
                "device_id": self._identity.device_id,
                "auth_code_flow": 0,
                "verification_hash": "",
                "force_regenerate": 0,
                "anonymous_token": credentials.anonymous_token,
                "is_switcher_flow": "",
                "access_token": "",
            },
        )
        url = response.get("auth_url")
        auth_hash = response.get("auth_hash")
        if not isinstance(url, str) or not url or len(url) > 4096:
            raise AuthenticationError("VK returned an invalid QR authorization URL.")
        if urlsplit(url).scheme not in {"https", "vk"}:
            raise AuthenticationError("VK returned an unsupported QR authorization URL.")
        if not isinstance(auth_hash, str) or not auth_hash or len(auth_hash) > 4096:
            raise AuthenticationError("VK returned an invalid QR authorization state.")
        expires_at = self._expiry(response.get("expires_in"))
        return QrChallenge(
            url=url,
            auth_hash=auth_hash,
            expires_at=expires_at,
            credentials=credentials,
        )

    def _wait_for_approval(
        self,
        session: SessionLike,
        challenge: QrChallenge,
        otp_provider: Callable[[], str],
    ) -> dict[str, Any]:
        otp_attempts = 0
        while self._time() < challenge.expires_at:
            response = self._api_method(
                session,
                challenge.credentials,
                "auth.checkAuthCode",
                {
                    "auth_hash": challenge.auth_hash,
                    "web_auth": 1,
                    "anonymous_token": challenge.credentials.anonymous_token,
                    "access_token": "",
                },
            )
            status = response.get("status")
            if status == 2:
                return response
            if status == 3:
                raise AuthenticationError("VK QR authorization was declined.")
            if status == 4:
                raise AuthenticationError("VK QR authorization expired.")
            if status == 5:
                otp_attempts += 1
                if otp_attempts > MAX_QR_OTP_ATTEMPTS:
                    raise AuthenticationError("Too many invalid VK QR confirmation codes.")
                code = otp_provider().strip()
                if not code or len(code) > 32 or any(ord(character) < 32 for character in code):
                    raise AuthenticationError("VK QR confirmation code has an invalid format.")
                self._api_method(
                    session,
                    challenge.credentials,
                    "auth.validateAuthCode",
                    {
                        "auth_hash": challenge.auth_hash,
                        "validation_code": code,
                        "anonymous_token": challenge.credentials.anonymous_token,
                        "access_token": "",
                    },
                )
                continue
            if status not in {0, 1}:
                raise AuthenticationError("VK returned an unsupported QR authorization state.")
            remaining = challenge.expires_at - self._time()
            if remaining > 0:
                self._sleep(min(QR_POLL_INTERVAL_SECONDS, remaining))
        raise AuthenticationError("VK QR authorization expired.")

    def _connect_web_session(
        self,
        session: SessionLike,
        credentials: CredentialsLike,
        approved: dict[str, Any],
    ) -> dict[str, Any]:
        token = approved.get("super_app_token")
        if not isinstance(token, str) or not token:
            raise AuthenticationError("VK approved QR login without a web session token.")
        response = session.post(
            VK_CONNECT_CODE_URL,
            data={
                "token": token,
                "uuid": credentials.uuid,
                "app_id": credentials.app_id,
                "flow_start_state": "",
                "is_external_carousel": "",
                "oauth_version": "",
                "sid": "",
                "oauth_force_hash": 0,
                "is_registration": 0,
                "oauth_response_type": "silent_token",
                "vkid_oauth_hash": "",
                "is_oauth_migrated_flow": 0,
                "oauth_state": "",
                "to": base64.b64encode(b"https://vk.ru/").decode("ascii"),
                "version": 1,
            },
            headers=AUTH_HEADERS,
        )
        payload = _json_object(response)
        if payload.get("type") != "okay" or not isinstance(payload.get("data"), dict):
            self._raise_response_error(payload)
        data = cast(dict[str, Any], payload["data"])
        next_step = data.get("next_step_url")
        if not isinstance(next_step, str) or not next_step:
            raise AuthenticationError("VK did not return the final QR authorization step.")
        session.get(_safe_vk_url(next_step))

        access_token = data.get("access_token")
        if not _cookie_jar_has_auth_cookie(session.cookies) and _optional_token(access_token):
            session.post(
                VK_WEB_TOKEN_URL,
                data={
                    "version": 1,
                    "app_id": VK_WEB_APP_ID,
                    "access_token": access_token,
                    "device_id": self._identity.device_id,
                },
                headers=AUTH_HEADERS,
            )
        # Kept so the session can be renewed later without another QR approval.
        return {"access_token": access_token, "super_app_token": token}

    def _api_method(
        self,
        session: SessionLike,
        credentials: CredentialsLike,
        method: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        response = session.post(
            f"{VK_API_BASE}/{method}",
            params={"v": credentials.api_version, "client_id": credentials.app_id},
            data=data,
            headers=AUTH_HEADERS,
        )
        payload = _json_object(response)
        if "error" in payload:
            error = payload["error"]
            self._raise_response_error(error if isinstance(error, dict) else payload)
        result = payload.get("response")
        if not isinstance(result, dict):
            raise AuthenticationError("VK returned an invalid QR authorization response.")
        return cast(dict[str, Any], result)

    def _expiry(self, value: object) -> float:
        now = self._time()
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            return now + DEFAULT_QR_LIFETIME_SECONDS
        candidate = float(value)
        lifetime = candidate - now if candidate > now else candidate
        if lifetime <= 0:
            return now + DEFAULT_QR_LIFETIME_SECONDS
        return now + min(lifetime, MAX_QR_LIFETIME_SECONDS)

    @staticmethod
    def _raise_response_error(payload: dict[str, Any]) -> Never:
        serialized = json.dumps(payload, ensure_ascii=True, default=str).casefold()
        if "captcha" in serialized or "not_robot" in serialized:
            raise HumanActionRequiredError("VK requires CAPTCHA before QR authorization.")
        if any(marker in serialized for marker in ("flood", "too many", "rate limit")):
            raise RateLimitedError("VK temporarily rate-limited QR authorization.")
        raise AuthenticationError("VK rejected QR authorization.")

    @classmethod
    def _raise_safe_flow_error(cls, exc: Exception) -> Never:
        message = str(exc).casefold()
        if "captcha" in message or "not_robot" in message:
            raise HumanActionRequiredError("VK requires CAPTCHA before QR authorization.") from exc
        if any(marker in message for marker in ("flood", "too many", "rate limit")):
            raise RateLimitedError("VK temporarily rate-limited QR authorization.") from exc
        raise AuthenticationError("VK QR authorization could not be completed.") from exc


def _optional_token(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _json_object(response: Any) -> dict[str, Any]:
    try:
        payload = response.json()
    except (TypeError, ValueError) as exc:
        raise AuthenticationError("VK returned a non-JSON authorization response.") from exc
    if not isinstance(payload, dict):
        raise AuthenticationError("VK returned an invalid authorization response.")
    return cast(dict[str, Any], payload)


def _safe_vk_url(value: str) -> str:
    url = urljoin("https://vk.ru/", value)
    parsed = urlsplit(url)
    try:
        unsafe_port = parsed.port not in {None, 443}
    except ValueError:
        unsafe_port = True
    if (
        parsed.scheme != "https"
        or parsed.hostname not in ALLOWED_NEXT_STEP_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or unsafe_port
    ):
        raise UnsafeRedirectError("VK returned an unsafe QR authorization redirect.")
    return url


def _cookie_jar_has_auth_cookie(cookies: Any) -> bool:
    return any(
        getattr(cookie, "name", None) in {"remixsid", "remixsid6"}
        and bool(getattr(cookie, "value", None))
        for cookie in cookies
    )


def _has_auth_cookie(cookies: list[dict[str, Any]]) -> bool:
    return any(
        cookie.get("name") in {"remixsid", "remixsid6"} and bool(cookie.get("value"))
        for cookie in cookies
    )
