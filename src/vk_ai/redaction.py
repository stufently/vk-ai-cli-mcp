from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REDACTED = "<redacted>"
MAX_DEPTH = 12
SECRET_KEY_MARKERS = frozenset(
    {
        "access_token",
        "refresh_token",
        "id_token",
        "token",
        "client_secret",
        "secret",
        "password",
        "authorization",
        "code_verifier",
        "code_challenge",
        "captcha",
        "api_key",
        "cookie",
        "remixsid",
        "otp",
        "sig",
    }
)
SECRET_EXACT_KEYS = frozenset({"pass"})
TOKEN_PATTERNS = (
    re.compile(r"vk1\.a\.[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b[0-9a-fA-F]{40,}\b"),
)


def _is_secret_key(key: str) -> bool:
    lowered = key.casefold()
    return lowered in SECRET_EXACT_KEYS or any(marker in lowered for marker in SECRET_KEY_MARKERS)


def redact(value: Any, *, _depth: int = 0) -> Any:
    """Recursively replace credentials and token-shaped values with a marker."""
    if _depth >= MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return REDACTED if any(pattern.search(value) for pattern in TOKEN_PATTERNS) else value
    if isinstance(value, Mapping):
        return {
            key: REDACTED
            if isinstance(key, str) and _is_secret_key(key)
            else redact(item, _depth=_depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, _depth=_depth + 1) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item, _depth=_depth + 1) for item in value)
    if isinstance(value, set):
        return {redact(item, _depth=_depth + 1) for item in value}
    return value


def redact_mapping(values: Mapping[str, Any]) -> dict[str, Any]:
    """Return a recursively sanitized copy of a mapping."""
    return dict(redact(values))
