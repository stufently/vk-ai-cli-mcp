from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from vk_ai.auth.manager import read_cookie_records
from vk_ai.constants import ALLOWED_VK_HOSTS
from vk_ai.exceptions import SessionDataError, UnsafeRedirectError


class VKWebClient:
    """Internal same-origin web client; public raw endpoint access is intentionally absent."""

    def __init__(
        self,
        cookie_file: Path,
        *,
        session: requests.Session | None = None,
        base_url: str = "https://vk.ru/",
    ) -> None:
        self._session = session or requests.Session()
        self._base_url = self._validated_url(base_url)
        self._load_cookies(cookie_file)
        self._session.headers.update(
            {
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru,en;q=0.8",
                "User-Agent": "Mozilla/5.0 vk-ai-cli-mcp/0.1",
            }
        )

    def _load_cookies(self, path: Path) -> None:
        for record in read_cookie_records(path):
            name = record.get("name")
            value = record.get("value")
            if not isinstance(name, str) or not isinstance(value, str):
                raise SessionDataError("Stored VK cookies have an invalid format.")
            kwargs: dict[str, Any] = {}
            for key in ("domain", "path"):
                if isinstance(record.get(key), str):
                    kwargs[key] = record[key]
            self._session.cookies.set(name, value, **kwargs)

    @staticmethod
    def _validated_url(url: str) -> str:
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").casefold()
        if parsed.scheme != "https" or hostname not in ALLOWED_VK_HOSTS:
            raise UnsafeRedirectError("Refusing a request outside the approved VK HTTPS hosts.")
        if parsed.username or parsed.password:
            raise UnsafeRedirectError("Credentials in request URLs are not allowed.")
        return url

    def request(
        self,
        method: str,
        path: str,
        *,
        data: Mapping[str, str] | None = None,
        params: Mapping[str, str] | None = None,
        timeout: float = 30,
        max_redirects: int = 5,
    ) -> requests.Response:
        """Execute an internal typed action request while validating every redirect."""
        url = self._validated_url(urljoin(self._base_url, path))
        current_method = method.upper()
        current_data = data
        for redirect_index in range(max_redirects + 1):
            response = self._session.request(
                current_method,
                url,
                data=current_data,
                params=params if redirect_index == 0 else None,
                timeout=timeout,
                allow_redirects=False,
            )
            if response.status_code not in {301, 302, 303, 307, 308}:
                return response
            location = response.headers.get("Location")
            if not location:
                return response
            if redirect_index == max_redirects:
                raise UnsafeRedirectError("VK response exceeded the redirect limit.")
            url = self._validated_url(urljoin(url, location))
            if response.status_code == 303 or (
                response.status_code in {301, 302} and current_method == "POST"
            ):
                current_method = "GET"
                current_data = None
        raise UnsafeRedirectError("VK response exceeded the redirect limit.")
