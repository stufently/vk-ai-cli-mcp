from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from pydantic import SecretStr
from vk_api import exceptions as vk_exceptions
from vk_api.vk_api import cookies_to_list

from vk_ai.auth.cookie_import import load_browser_cookies
from vk_ai.auth.cookie_login import CookieOnlyVkApi, build_cookie_api, restore_saved_cookies
from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.auth.lifecycle import SESSION_STATE_FILENAME, SessionLifecycle, SessionOutcome
from vk_ai.auth.models import AuthState, AuthStatus
from vk_ai.auth.qr_login import QrLoginResult, QrWebLogin
from vk_ai.auth.session_state import SessionState, SessionStateStore, utc_now
from vk_ai.config import proxy_fingerprint
from vk_ai.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    HumanActionRequiredError,
    IdentityMismatchError,
    InvalidCredentialsError,
    RateLimitedError,
    SessionDataError,
    SessionUnavailableError,
    VKAIError,
)
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.manager import ProfileManager, _atomic_write_bytes


class CaptchaLike(Protocol):
    redirect_uri: str | None

    def get_url(self) -> str: ...

    def get_image(self) -> bytes: ...

    def try_again(
        self,
        key: str | None = None,
        success_token: str | None = None,
    ) -> Any: ...


ApiFactory = Callable[..., CookieOnlyVkApi]
QrFactory = Callable[..., QrWebLogin]
OwnerReader = Callable[[CookieOnlyVkApi], int]
OWNER_PROBE_URL = "https://vk.ru/feed2.php"


def read_api_owner(api: CookieOnlyVkApi) -> int:
    """Ask VK which account the freshly authenticated web session belongs to."""
    # Imported here: vk_ai.account pulls in the web client, which imports this module.
    from vk_ai.account.identity import parse_feed_identity

    response = api.http.get(OWNER_PROBE_URL)
    status = getattr(response, "status_code", 200)
    if status in {408, 429} or 500 <= status < 600:
        raise SessionUnavailableError("VK could not confirm the account right now; try again.")
    return parse_feed_identity(response)


def captcha_challenge_url(url: str) -> str:
    """Make a standalone VK ID challenge return its success token in the URL."""
    parsed = urlparse(url)
    if parsed.netloc != "id.vk.ru" or parsed.path != "/not_robot_captcha":
        return url
    query = parse_qs(parsed.query, keep_blank_values=True)
    query.setdefault("redirect", ["https://id.vk.ru/blank.html"])
    return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))


class CookieAuthManager:
    def __init__(
        self,
        profiles: ProfileManager,
        *,
        api_factory: ApiFactory = build_cookie_api,
        qr_factory: QrFactory = QrWebLogin,
        owner_reader: OwnerReader = read_api_owner,
    ) -> None:
        self.profiles = profiles
        self._api_factory = api_factory
        self._qr_factory = qr_factory
        self._owner_reader = owner_reader

    def login(
        self,
        profile: str,
        login: str,
        password: SecretStr,
        otp_provider: Callable[[], str],
        captcha_provider: Callable[[str, bytes | None, str | None], str],
    ) -> AuthStatus:
        paths = self.profiles.paths(profile)
        self.profiles.get(profile)

        def auth_handler() -> tuple[str, bool]:
            return otp_provider(), True

        def captcha_handler(raw_captcha: Any) -> Any:
            captcha = cast(CaptchaLike, raw_captcha)
            try:
                image = captcha.get_image()
            except Exception:
                image = None
            challenge_url = (
                captcha_challenge_url(captcha.redirect_uri) if captcha.redirect_uri else None
            )
            answer = captcha_provider(captcha.get_url(), image, challenge_url)
            if captcha.redirect_uri:
                success_token = parse_qs(urlparse(answer).query).get("success_token", [answer])[0]
                return captcha.try_again(success_token=success_token)
            return captcha.try_again(answer)

        with profile_lock(paths.lock):
            metadata = self.profiles.get(profile)
            previous = paths.cookies.read_bytes() if paths.cookies.is_file() else None
            api = self._api_factory(
                login=login,
                password=password.get_secret_value(),
                cookie_file=str(paths.cookies),
                auth_handler=auth_handler,
                captcha_handler=captcha_handler,
                identity=metadata.device,
            )
            try:
                # An explicit password login must authenticate these credentials; with
                # reauth=False vk_api would silently keep whichever account is saved.
                api.auth(reauth=True)
                if api.token is not None:
                    raise AuthenticationError(
                        "Unsafe token authentication stage was unexpectedly enabled."
                    )
                owner_id = self._read_login_owner(api)
                if metadata.owner_id is not None and metadata.owner_id != owner_id:
                    raise IdentityMismatchError(
                        "These credentials belong to a different VK account than this profile owns."
                    )
            except BaseException as exc:
                _restore_cookie_file(paths.cookies, previous)
                if isinstance(exc, VKAIError) or not isinstance(exc, Exception):
                    raise
                self._raise_safe_auth_error(exc)

            _save_api_cookies(api)
            # Renewal material from an earlier session may belong to another account.
            self._session_store(profile).clear()
            current = self.profiles.get(profile)
            updates: dict[str, Any] = {}
            if current.login_hint is not None:
                updates["login_hint"] = login
            if current.owner_id is None:
                updates["owner_id"] = owner_id
            if updates:
                self.profiles.save(current.model_copy(update=updates))
        return AuthStatus(profile=profile, state=AuthState.AUTHENTICATED)

    def _read_login_owner(self, api: CookieOnlyVkApi) -> int:
        try:
            return self._owner_reader(api)
        except VKAIError:
            raise
        except Exception as exc:
            raise SessionUnavailableError(
                "VK accepted the login, but the account could not be verified; try again."
            ) from exc

    def login_qr(
        self,
        profile: str,
        challenge_handler: Callable[[str, int], None],
        otp_provider: Callable[[], str],
    ) -> AuthStatus:
        paths = self.profiles.paths(profile)
        self.profiles.get(profile)
        with profile_lock(paths.lock):
            metadata = self.profiles.get(profile)
            result: QrLoginResult = self._qr_factory(identity=metadata.device).login(
                challenge_handler, otp_provider
            )
            if metadata.owner_id is not None and metadata.owner_id != result.owner_id:
                raise IdentityMismatchError(
                    "QR approval returned a different VK account than this profile owns."
                )
            store = SecureCookieConfig(profile, filename=str(paths.cookies))
            store.cookies = result.cookies
            store.save()
            self._session_store(profile).save(
                SessionState(
                    access_token=result.access_token,
                    super_app_token=result.super_app_token,
                    issued_at=utc_now(),
                    last_seen_at=utc_now(),
                    proxy_fingerprint=proxy_fingerprint(),
                )
            )
            if metadata.owner_id is None:
                self.profiles.save(metadata.model_copy(update={"owner_id": result.owner_id}))
        return AuthStatus(profile=profile, state=AuthState.AUTHENTICATED)

    def status(self, profile: str) -> AuthStatus:
        paths = self.profiles.paths(profile)
        metadata = self.profiles.get(profile)
        if not paths.cookies.is_file():
            return AuthStatus(profile=profile, state=AuthState.LOGGED_OUT)
        challenge = self._session_store(profile).load().challenge
        if challenge is not None and challenge.is_blocking():
            # Checking anyway during the backoff is exactly what VK's anti-bot watches for.
            return AuthStatus(
                profile=profile,
                state=AuthState.CHALLENGE_REQUIRED,
                detail=f"VK asked for a verification: {challenge.url}",
            )
        try:
            with profile_lock(paths.lock):
                api = self._api_factory(
                    login=metadata.login_hint or "saved-session",
                    password=None,
                    cookie_file=str(paths.cookies),
                    identity=metadata.device,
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
            self._session_store(profile).clear()

    def _session_store(self, profile: str) -> SessionStateStore:
        paths = self.profiles.paths(profile)
        return SessionStateStore(paths.directory / SESSION_STATE_FILENAME)

    def ensure(
        self,
        profile: str,
        *,
        prober: Any = None,
        refresher: Any = None,
    ) -> SessionOutcome:
        """Return a usable session, renewing it silently when VK let the old one lapse."""
        from vk_ai.auth.renewal import probe_session, renew_session

        lifecycle = SessionLifecycle(
            self.profiles,
            prober=prober or probe_session,
            refresher=refresher or renew_session,
        )
        paths = self.profiles.paths(profile)
        with profile_lock(paths.lock):
            return lifecycle.ensure(profile)

    def import_cookies(self, profile: str, source: Path, *, replace: bool = False) -> int:
        """Import a browser JSON export without exposing cookie values."""
        paths = self.profiles.paths(profile)
        self.profiles.get(profile)
        cookies = load_browser_cookies(source)
        with profile_lock(paths.lock):
            if paths.cookies.exists() and not replace:
                raise SessionDataError(
                    "This profile already has saved cookies; pass --replace to overwrite them."
                )
            store = SecureCookieConfig(profile, filename=str(paths.cookies))
            store.cookies = cookies
            store.save()
            # Imported cookies come with no renewal token; keeping the old one would let
            # a later renewal resurrect a different account.
            self._session_store(profile).clear()
        return len(cookies)

    @staticmethod
    def _looks_rate_limited(exc: Exception) -> bool:
        message = str(exc).casefold()
        return any(
            marker in message
            for marker in ("flood", "too many requests", "rate limit", "password_bruteforce")
        )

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


def _save_api_cookies(api: CookieOnlyVkApi) -> None:
    """Persist cookies VK set after vk_api saved them, e.g. on the owner check."""
    http = getattr(api, "http", None)
    storage = getattr(api, "storage", None)
    if http is None or storage is None:
        return
    storage.cookies = cookies_to_list(http.cookies)
    storage.save()


def _restore_cookie_file(path: Path, previous: bytes | None) -> None:
    if previous is None:
        path.unlink(missing_ok=True)
    else:
        _atomic_write_bytes(path, previous)


def read_cookie_records(path: Path) -> list[dict[str, Any]]:
    """Load saved cookie records for internal web clients without exposing credentials."""
    store = SecureCookieConfig("saved-session", filename=str(path))
    value = store.setdefault("cookies", [])
    return [dict(item) for item in value if isinstance(item, dict)]
