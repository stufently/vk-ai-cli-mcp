from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from http.cookiejar import Cookie
from pathlib import Path
from typing import Any, cast

from requests.cookies import create_cookie as requests_create_cookie
from vk_api.vk_api import cookies_to_list

from vk_ai.exceptions import SessionDataError

MAX_COOKIE_FILE_BYTES = 4 * 1024 * 1024
MAX_COOKIE_COUNT = 1_000
AUTH_COOKIE_NAMES = frozenset({"remixsid", "remixsid6"})
ALLOWED_COOKIE_DOMAINS = frozenset(
    {
        "api.vk.ru",
        "id.vk.ru",
        "login.vk.ru",
        "m.vk.com",
        "m.vk.ru",
        "vk.com",
        "vk.ru",
        "www.vk.com",
        "www.vk.ru",
    }
)
COOKIE_NAME_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,256}\Z")
create_cookie = cast(Callable[..., Cookie], requests_create_cookie)


def load_browser_cookies(path: Path) -> list[dict[str, Any]]:
    """Read and normalize a JSON browser-cookie export for vk_api storage."""
    try:
        if path.stat().st_size > MAX_COOKIE_FILE_BYTES:
            raise SessionDataError("Cookie import file is too large.")
        payload = json.loads(path.read_text(encoding="utf-8"))
    except SessionDataError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise SessionDataError("Cookie import file is unreadable or is not valid JSON.") from exc

    raw_cookies: object
    if isinstance(payload, list):
        raw_cookies = payload
    elif isinstance(payload, dict):
        raw_cookies = payload.get("cookies")
    else:
        raw_cookies = None
    if not isinstance(raw_cookies, list):
        raise SessionDataError(
            "Cookie import JSON must be a list or an object containing a cookies list."
        )
    if not raw_cookies or len(raw_cookies) > MAX_COOKIE_COUNT:
        raise SessionDataError("Cookie import must contain between 1 and 1000 cookies.")

    normalized: dict[tuple[str, str, str], dict[str, Any]] = {}
    for raw in raw_cookies:
        record = _normalize_cookie(raw)
        key = (record["name"], record["domain"], record["path"])
        normalized[key] = record

    records = list(normalized.values())
    if not any(record["name"] in AUTH_COOKIE_NAMES for record in records):
        raise SessionDataError("Cookie import does not contain a VK web session cookie.")
    return records


def _normalize_cookie(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SessionDataError("Every imported cookie must be a JSON object.")

    name = raw.get("name")
    value = raw.get("value")
    domain_value = raw.get("domain")
    path_value = raw.get("path", "/")
    if not isinstance(name, str) or not COOKIE_NAME_RE.fullmatch(name):
        raise SessionDataError("An imported cookie has an invalid name.")
    if (
        not isinstance(value, str)
        or len(value) > 16_384
        or ";" in value
        or _has_control_character(value)
    ):
        raise SessionDataError("An imported cookie has an invalid value.")
    if not isinstance(domain_value, str):
        raise SessionDataError("Every imported cookie must have a VK domain.")
    domain = domain_value.strip().casefold()
    bare_domain = domain.removeprefix(".")
    if bare_domain not in ALLOWED_COOKIE_DOMAINS or domain not in {
        bare_domain,
        f".{bare_domain}",
    }:
        raise SessionDataError("Cookie import contains a domain outside VK.")
    if (
        not isinstance(path_value, str)
        or not path_value.startswith("/")
        or ";" in path_value
        or _has_control_character(path_value)
    ):
        raise SessionDataError("An imported cookie has an invalid path.")

    secure_value = raw.get("secure", True)
    if not isinstance(secure_value, bool):
        raise SessionDataError("An imported cookie has an invalid secure flag.")
    http_only_value = raw.get("httpOnly")
    if http_only_value is None and isinstance(raw.get("rest"), dict):
        http_only_value = raw["rest"].get("HttpOnly")
    if http_only_value is not None and not isinstance(http_only_value, bool):
        raise SessionDataError("An imported cookie has an invalid HttpOnly flag.")

    expires = _expires(raw.get("expirationDate", raw.get("expires")))
    cookie = create_cookie(
        name,
        value,
        domain=domain,
        path=path_value,
        secure=secure_value,
        expires=expires,
        rest={"HttpOnly": http_only_value} if http_only_value else {},
    )
    record = dict(cookies_to_list([cookie])[0])
    record["expires"] = expires
    record["discard"] = expires is None
    return record


def _expires(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise SessionDataError("An imported cookie has an invalid expiration time.")
    if not math.isfinite(value):
        raise SessionDataError("An imported cookie has an invalid expiration time.")
    return int(value) if value > 0 else None


def _has_control_character(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)
