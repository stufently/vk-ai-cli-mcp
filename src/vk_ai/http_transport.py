from __future__ import annotations

import time
from collections.abc import Iterator
from http.cookiejar import Cookie
from typing import Any, Literal, cast

from curl_cffi.requests import Session as CurlSession
from curl_cffi.requests.cookies import Cookies
from curl_cffi.requests.exceptions import RequestException
from curl_cffi.requests.models import Response
from requests import RequestException as RequestsCompatibilityError

from vk_ai.config import ProxySettings, Settings

REQUEST_TIMEOUT_SECONDS = 30
SAFE_GET_RETRY_COUNT = 2
BROWSER_IMPERSONATE_TARGET = "chrome"
HttpMethod = Literal["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD", "TRACE", "PATCH", "QUERY"]


class VkCookieJar:
    """Make curl_cffi cookies compatible with vk_api's jconfig helpers."""

    def __init__(self, cookies: Cookies) -> None:
        self._cookies = cookies

    def __iter__(self) -> Iterator[Cookie]:
        return iter(self._cookies.jar)

    def __getitem__(self, name: str) -> str:
        return self._cookies[name]

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._cookies

    def set_cookie(self, cookie: Cookie) -> None:
        self._cookies.jar.set_cookie(cookie)

    def set(
        self,
        name: str,
        value: str,
        domain: str = "",
        path: str = "/",
        secure: bool = False,
    ) -> None:
        self._cookies.set(name, value, domain=domain, path=path, secure=secure)

    def get(self, name: str, default: str | None = None, **kwargs: Any) -> str | None:
        return self._cookies.get(name, default=default, **kwargs)

    def pop(self, name: str, default: Any = None) -> Any:
        return self._cookies.pop(name, default)

    def clear(self, domain: str | None = None, path: str | None = None) -> None:
        self._cookies.clear(domain=domain, path=path)

    def get_dict(self, domain: str | None = None, path: str | None = None) -> dict[str, str]:
        return self._cookies.get_dict(domain=domain, path=path)


class BrowserLikeSession:
    """Requests-compatible HTTP/2 session with one stable browser transport profile."""

    def __init__(self, *, proxy: ProxySettings | None = None) -> None:
        resolved_proxy = proxy if proxy is not None else Settings.from_environment().proxy
        proxy_options: dict[str, Any] = {}
        if resolved_proxy is not None:
            proxy_options["proxy"] = resolved_proxy.url
            if resolved_proxy.auth is not None:
                proxy_options["proxy_auth"] = resolved_proxy.auth
        self._session: CurlSession[Response] = CurlSession(
            impersonate=BROWSER_IMPERSONATE_TARGET,
            timeout=REQUEST_TIMEOUT_SECONDS,
            headers={"Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"},
            **proxy_options,
        )
        self.headers = self._session.headers
        self.cookies = VkCookieJar(self._session.cookies)
        self.impersonate = self._session.impersonate
        self.proxy_configured = resolved_proxy is not None

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        normalized_method = cast(HttpMethod, method.upper())
        kwargs.setdefault("timeout", REQUEST_TIMEOUT_SECONDS)
        safe = normalized_method in {"GET", "HEAD"}
        attempts = SAFE_GET_RETRY_COUNT + 1 if safe else 1
        for attempt in range(attempts):
            try:
                return self._session.request(normalized_method, url, **kwargs)
            except RequestException as exc:
                if attempt + 1 == attempts:
                    raise RequestsCompatibilityError("VK HTTP transport request failed.") from exc
                time.sleep(0.25 * (attempt + 1))
        raise AssertionError("unreachable")

    def get(self, url: str, params: Any = None, **kwargs: Any) -> Any:
        if params is not None:
            kwargs["params"] = params
        return self.request("GET", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> Any:
        return self.request("HEAD", url, **kwargs)

    def post(self, url: str, data: Any = None, json: Any = None, **kwargs: Any) -> Any:
        if data is not None:
            kwargs["data"] = data
        if json is not None:
            kwargs["json"] = json
        return self.request("POST", url, **kwargs)

    def close(self) -> None:
        self._session.close()


def build_http_session() -> BrowserLikeSession:
    return BrowserLikeSession()
