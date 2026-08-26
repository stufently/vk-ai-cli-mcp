from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from vk_api import VkApi
from vk_api.vk_api import DEFAULT_USERAGENT, set_cookies_from_list

from vk_ai.auth.cookie_store import SecureCookieConfig

REQUEST_TIMEOUT_SECONDS = 30
SAFE_GET_RETRY_COUNT = 2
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


class TimeoutSession(requests.Session):
    """Apply finite timeouts and adapt vk_api's stale web-login bootstrap."""

    def __init__(self) -> None:
        super().__init__()
        self.headers["User-Agent"] = DEFAULT_USERAGENT
        safe_get_retries = Retry(
            total=SAFE_GET_RETRY_COUNT,
            connect=SAFE_GET_RETRY_COUNT,
            read=SAFE_GET_RETRY_COUNT,
            status=0,
            allowed_methods=frozenset({"GET", "HEAD"}),
            backoff_factor=0.25,
            raise_on_status=False,
        )
        self.mount("https://", HTTPAdapter(max_retries=safe_get_retries))

    def request(  # type: ignore[override]
        self,
        method: str | bytes,
        url: str | bytes,
        **kwargs: Any,
    ) -> requests.Response:
        kwargs.setdefault("timeout", REQUEST_TIMEOUT_SECONDS)
        if method.upper() == "GET" and url == VK_ROOT_URL:
            # vk_api only uses this preflight for cookies and legacy-page detection.
            # Following the anonymous redirect downloads a large page unnecessarily.
            kwargs["allow_redirects"] = False
        if method.upper() == "GET" and url == LEGACY_WEB_LOGIN_URL:
            url = build_web_login_url()
        return super().request(method, url, **kwargs)


class CookieOnlyVkApi(VkApi):  # type: ignore[misc]
    """VK web login with the official-app OAuth/token stage deliberately disabled."""

    def _api_login(self) -> None:
        self.token = None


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
        session=TimeoutSession(),
    )


def restore_saved_cookies(api: CookieOnlyVkApi) -> None:
    cookies = api.storage.setdefault("cookies", [])
    set_cookies_from_list(api.http.cookies, cookies)
