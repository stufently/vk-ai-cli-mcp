from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlencode

import vk_api.vk_api as vk_api_module
from vk_api import VkApi
from vk_api.credentials import WebLoginCredentials
from vk_api.vk_api import set_cookies_from_list

from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.http_transport import BrowserLikeSession
from vk_ai.identity import DeviceIdentity, generate_device_identity

LEGACY_WEB_LOGIN_URL = "https://m.vk.ru/join?vkid_auth_type=sign_in"
VK_ROOT_URL = "https://vk.ru/"
CURRENT_WEB_LOGIN_URL = "https://id.vk.ru/auth"
VK_ID_MOBILE_WEB_APP_ID = 7934655
VK_ID_SDK_VERSION = "1.3.0"

# vk_api logs the session cookie and tokens at INFO; keep them out of any host's log config.
logging.getLogger("vk_api").setLevel(logging.WARNING)


def build_web_login_url(identity: DeviceIdentity | None = None) -> str:
    """Build the current first-party mobile-web VK ID bootstrap URL."""
    # A fresh uuid on every call makes VK treat each login as an unknown device.
    request_uuid = identity.uuid if identity is not None else generate_device_identity().uuid
    query = urlencode(
        {
            "app_id": VK_ID_MOBILE_WEB_APP_ID,
            "uuid": request_uuid,
            "v": VK_ID_SDK_VERSION,
            "sdk_type": "vkid",
            "response_type": "silent_token",
            "redirect_uri": "https://m.vk.ru/login?vkid_auth_type=sign_in",
            "is_redesigned": 1,
        }
    )
    return f"{CURRENT_WEB_LOGIN_URL}?{query}"


class CookieOnlyVkApi(VkApi):  # type: ignore[misc]
    """VK web login with the official-app OAuth/token stage deliberately disabled."""

    identity: DeviceIdentity | None = None

    def _api_login(self) -> None:
        self.token = None

    def auth(self, *args: Any, **kwargs: Any) -> Any:
        # vk_api constructs WebLoginCredentials itself, and that constructor mints a new
        # device id every time. Swapping the class is the only seam it leaves us.
        if self.identity is None:
            return super().auth(*args, **kwargs)
        with pinned_credentials(self.identity):
            return super().auth(*args, **kwargs)


class PinnedWebLoginCredentials(WebLoginCredentials):  # type: ignore[misc]
    """VK ID credentials that report the profile's stable device instead of a new one."""

    _identity: DeviceIdentity | None = None

    def bind(self, identity: DeviceIdentity) -> None:
        self._identity = identity
        self.device_id = identity.device_id

    @property
    def uuid(self) -> str:
        if self._identity is not None:
            return self._identity.uuid
        return str(self._config["data"]["uuid"])


class VKLoginSession(BrowserLikeSession):
    """Browser-like transport plus the compatibility redirects required by vk_api."""

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        if method.upper() == "GET" and url == VK_ROOT_URL:
            # vk_api only uses this preflight for cookies and legacy-page detection.
            kwargs["allow_redirects"] = False
        if method.upper() == "GET" and url == LEGACY_WEB_LOGIN_URL:
            url = build_web_login_url(self.identity)
        return super().request(method, url, **kwargs)


# Reentrant: the same thread may nest logins, and a plain Lock would self-deadlock.
_CREDENTIALS_PATCH_LOCK = threading.RLock()


@contextmanager
def pinned_credentials(identity: DeviceIdentity) -> Iterator[None]:
    """Make vk_api build credentials that report this profile's device.

    vk_api offers no per-instance seam, so the class is swapped process-wide; the lock
    keeps two profiles logging in at once from borrowing each other's device.
    """

    class BoundCredentials(PinnedWebLoginCredentials):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.bind(identity)

    with _CREDENTIALS_PATCH_LOCK:
        original = vk_api_module.WebLoginCredentials
        vk_api_module.WebLoginCredentials = BoundCredentials
        try:
            yield
        finally:
            vk_api_module.WebLoginCredentials = original


def build_cookie_api(
    *,
    login: str,
    password: str | None,
    cookie_file: str,
    auth_handler: Any = None,
    captcha_handler: Any = None,
    identity: DeviceIdentity | None = None,
) -> CookieOnlyVkApi:
    api = CookieOnlyVkApi(
        login=login,
        password=password,
        auth_handler=auth_handler,
        captcha_handler=captcha_handler,
        config=SecureCookieConfig,
        config_filename=cookie_file,
        api_version="5.199",
        session=VKLoginSession(identity=identity),
    )
    api.identity = identity
    return api


def restore_saved_cookies(api: CookieOnlyVkApi) -> None:
    cookies = api.storage.setdefault("cookies", [])
    set_cookies_from_list(api.http.cookies, cookies)
