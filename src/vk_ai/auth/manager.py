from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast

from pydantic import SecretStr
from vk_api import exceptions as vk_exceptions

from vk_ai.auth.cookie_login import CookieOnlyVkApi, build_cookie_api, restore_saved_cookies
from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.auth.models import AuthState, AuthStatus
from vk_ai.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    HumanActionRequiredError,
    InvalidCredentialsError,
    RateLimitedError,
    VKAIError,
)
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.manager import ProfileManager


class CaptchaLike(Protocol):
    def get_url(self) -> str: ...

    def try_again(self, key: str) -> Any: ...


ApiFactory = Callable[..., CookieOnlyVkApi]


class CookieAuthManager:
    def __init__(
        self,
        profiles: ProfileManager,
        *,
        api_factory: ApiFactory = build_cookie_api,
    ) -> None:
        self.profiles = profiles
        self._api_factory = api_factory

    def login(
        self,
        profile: str,
        login: str,
        password: SecretStr,
        otp_provider: Callable[[], str],
        captcha_provider: Callable[[str], str],
    ) -> AuthStatus:
        paths = self.profiles.paths(profile)
        self.profiles.get(profile)

        def auth_handler() -> tuple[str, bool]:
            return otp_provider(), True

        def captcha_handler(raw_captcha: Any) -> Any:
            captcha = cast(CaptchaLike, raw_captcha)
            return captcha.try_again(captcha_provider(captcha.get_url()))

        with profile_lock(paths.lock):
            api = self._api_factory(
                login=login,
                password=password.get_secret_value(),
                cookie_file=str(paths.cookies),
                auth_handler=auth_handler,
                captcha_handler=captcha_handler,
            )
            try:
                api.auth(reauth=False)
            except Exception as exc:
                self._raise_safe_auth_error(exc)

            if api.token is not None:
                raise AuthenticationError(
                    "Unsafe token authentication stage was unexpectedly enabled."
                )

            current = self.profiles.get(profile)
            if current.login_hint is not None:
                self.profiles.save(current.model_copy(update={"login_hint": login}))
        return AuthStatus(profile=profile, state=AuthState.AUTHENTICATED)

    def status(self, profile: str) -> AuthStatus:
        paths = self.profiles.paths(profile)
        metadata = self.profiles.get(profile)
        if not paths.cookies.is_file():
            return AuthStatus(profile=profile, state=AuthState.LOGGED_OUT)
        try:
            with profile_lock(paths.lock):
                api = self._api_factory(
                    login=metadata.login_hint or "saved-session",
                    password=None,
                    cookie_file=str(paths.cookies),
                )
                restore_saved_cookies(api)
                authenticated = bool(api.check_sid())
        except VKAIError:
            raise
        except Exception as exc:
            if self._looks_rate_limited(exc):
                return AuthStatus(
                    profile=profile,
                    state=AuthState.RATE_LIMITED,
                    detail="VK temporarily limited the session check.",
                )
            return AuthStatus(
                profile=profile,
                state=AuthState.UNKNOWN,
                detail="The saved session could not be checked.",
            )
        return AuthStatus(
            profile=profile,
            state=AuthState.AUTHENTICATED if authenticated else AuthState.LOGGED_OUT,
        )

    def clear(self, profile: str) -> None:
        paths = self.profiles.paths(profile)
        self.profiles.get(profile)
        with profile_lock(paths.lock):
            paths.cookies.unlink(missing_ok=True)

    @staticmethod
    def _looks_rate_limited(exc: Exception) -> bool:
        message = str(exc).casefold()
        return "flood" in message or "too many requests" in message or "rate limit" in message

    @classmethod
    def _raise_safe_auth_error(cls, exc: Exception) -> None:
        if isinstance(exc, vk_exceptions.BadPassword):
            raise InvalidCredentialsError("VK rejected the login or password.") from exc
        if isinstance(exc, vk_exceptions.AccountBlocked):
            raise AccountRestrictedError(
                "VK reports that this account is blocked or restricted."
            ) from exc
        if isinstance(exc, (vk_exceptions.SecurityCheck, vk_exceptions.Captcha)):
            raise HumanActionRequiredError(
                "VK requires an additional interactive verification."
            ) from exc
        if cls._looks_rate_limited(exc):
            raise RateLimitedError("VK rate-limited the login. Wait before trying again.") from exc
        if isinstance(exc, (vk_exceptions.AuthError, vk_exceptions.ApiError)):
            raise AuthenticationError("VK authentication failed.") from exc
        raise AuthenticationError("VK authentication could not be completed.") from exc


def read_cookie_records(path: Path) -> list[dict[str, Any]]:
    """Load saved cookie records for internal web clients without exposing credentials."""
    store = SecureCookieConfig("saved-session", filename=str(path))
    value = store.setdefault("cookies", [])
    return [dict(item) for item in value if isinstance(item, dict)]
