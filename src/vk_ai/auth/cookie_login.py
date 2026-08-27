from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlencode

from vk_api import VkApi
from vk_api.vk_api import set_cookies_from_list

from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.http_transport import BrowserLikeSession

LEGACY_WEB_LOGIN_URL = "https://m.vk.ru/join?vkid_auth_type=sign_in"
VK_ROOT_URL = "https://vk.ru/"
CURRENT_WEB_LOGIN_URL = "https://id.vk.ru/auth"
VK_ID_MOBILE_WEB_APP_ID = 7934655
VK_ID_SDK_VERSION = "1.3.0"
VK_ID_UUID_ALPHABET = "qazwsxedcrfvtgbyhnujmikol"


def build_web_login_url() -> str:
    """Build the current first-party mobile-web VK ID bootstrap URL."""
    request_uuid = "".join(secrets.choice(VK_ID_UUID_ALPHABET) for _ in range(6))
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

    def _api_login(self) -> None:
        self.token = None


class VKLoginSession(BrowserLikeSession):
    """Browser-like transport plus the compatibility redirects required by vk_api."""

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        if method.upper() == "GET" and url == VK_ROOT_URL:
            # vk_api only uses this preflight for cookies and legacy-page detection.
            kwargs["allow_redirects"] = False
        if method.upper() == "GET" and url == LEGACY_WEB_LOGIN_URL:
            url = build_web_login_url()
        return super().request(method, url, **kwargs)


def build_cookie_api(
    *,
    login: str,
    password: str | None,
    cookie_file: str,
    auth_handler: Any = None,
    captcha_handler: Any = None,
) -> CookieOnlyVkApi:
    return CookieOnlyVkApi(
        login=login,
        password=password,
        auth_handler=auth_handler,
        captcha_handler=captcha_handler,
        config=SecureCookieConfig,
        config_filename=cookie_file,
        api_version="5.199",
        session=VKLoginSession(),
    )


def restore_saved_cookies(api: CookieOnlyVkApi) -> None:
    cookies = api.storage.setdefault("cookies", [])
    set_cookies_from_list(api.http.cookies, cookies)
