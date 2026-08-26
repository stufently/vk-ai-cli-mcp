from __future__ import annotations

from typing import Any

from vk_api import VkApi
from vk_api.vk_api import set_cookies_from_list

from vk_ai.auth.cookie_store import SecureCookieConfig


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
    )


def restore_saved_cookies(api: CookieOnlyVkApi) -> None:
    cookies = api.storage.setdefault("cookies", [])
    set_cookies_from_list(api.http.cookies, cookies)
