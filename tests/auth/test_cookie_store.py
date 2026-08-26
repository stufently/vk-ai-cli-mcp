from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from vk_ai.auth.cookie_store import SecureCookieConfig


def test_cookie_store_persists_only_cookies(tmp_path: Path) -> None:
    path = tmp_path / "profile" / "cookies.json"
    store = SecureCookieConfig("phone-number", filename=str(path))
    store.cookies = [{"name": "remixsid", "value": "secret-session"}]
    store.token = {"access_token": "must-not-be-written"}
    store.password = "must-not-be-written"

    store.save()

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload) == {"schema_version", "cookies"}
    assert payload["cookies"][0]["value"] == "secret-session"
    assert "must-not-be-written" not in path.read_text(encoding="utf-8")
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_cookie_store_repr_does_not_contain_values(tmp_path: Path) -> None:
    path = tmp_path / "cookies.json"
    store = SecureCookieConfig("private-login", filename=str(path))
    store.cookies = [{"name": "remixsid", "value": "private-cookie"}]

    representation = repr(store)

    assert "private-login" not in representation
    assert "private-cookie" not in representation


def test_cookie_store_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "cookies.json"
    first = SecureCookieConfig("profile", filename=str(path))
    cookies = [{"name": "remixsid", "value": "value", "domain": ".vk.ru", "path": "/"}]
    first.cookies = cookies
    first.save()

    second = SecureCookieConfig("profile", filename=str(path))

    assert second.setdefault("cookies", []) == cookies
    assert second.setdefault("token", None) is None
