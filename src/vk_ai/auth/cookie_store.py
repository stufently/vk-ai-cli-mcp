from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from vk_ai.constants import COOKIE_SCHEMA_VERSION
from vk_ai.exceptions import SessionDataError
from vk_ai.profiles.manager import _atomic_json_write


class SecureCookieConfig:
    """Minimal jconfig-compatible storage that persists cookies and nothing else."""

    _INTERNAL_NAMES = frozenset({"section_name", "_path", "_data"})

    def __init__(self, section_name: str, *, filename: str) -> None:
        object.__setattr__(self, "section_name", section_name)
        object.__setattr__(self, "_path", Path(filename))
        object.__setattr__(self, "_data", self._read())

    def _read(self) -> dict[str, Any]:
        path: Path = object.__getattribute__(self, "_path")
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SessionDataError("Stored VK session data is unreadable.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("cookies", []), list):
            raise SessionDataError("Stored VK session data has an invalid format.")
        return {"cookies": payload.get("cookies", [])}

    @property
    def path(self) -> Path:
        return cast(Path, object.__getattribute__(self, "_path"))

    def setdefault(self, key: str, default: Any = None) -> Any:
        data: dict[str, Any] = object.__getattribute__(self, "_data")
        return data.setdefault(key, default)

    def clear_section(self) -> None:
        data: dict[str, Any] = object.__getattribute__(self, "_data")
        data.clear()

    def save(self) -> None:
        data: dict[str, Any] = object.__getattribute__(self, "_data")
        cookies = data.get("cookies", [])
        if not isinstance(cookies, list):
            raise SessionDataError("Refusing to persist malformed VK cookies.")
        _atomic_json_write(
            self.path,
            {"schema_version": COOKIE_SCHEMA_VERSION, "cookies": cookies},
        )

    def __getattr__(self, name: str) -> Any:
        data: dict[str, Any] = object.__getattribute__(self, "_data")
        return data.get(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in self._INTERNAL_NAMES:
            object.__setattr__(self, name, value)
            return
        data: dict[str, Any] = object.__getattribute__(self, "_data")
        data[name] = value

    def __repr__(self) -> str:
        return f"{type(self).__name__}(path={self.path!s})"
