from collections.abc import Mapping
from typing import Any

REDACTED = "<redacted>"
SECRET_FIELDS = frozenset(
    {"password", "pass", "otp", "code", "captcha", "cookie", "cookies", "remixsid", "token"}
)


def redact_mapping(values: Mapping[str, Any]) -> dict[str, Any]:
    """Return a shallow copy with common credential fields redacted."""
    return {
        key: REDACTED if key.casefold() in SECRET_FIELDS else value for key, value in values.items()
    }
