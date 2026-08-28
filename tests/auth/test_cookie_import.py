from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from vk_ai.auth.cookie_import import load_browser_cookies
from vk_ai.auth.manager import CookieAuthManager
from vk_ai.exceptions import SessionDataError
from vk_ai.profiles.manager import ProfileManager


def write_export(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def browser_cookie(
    *,
    name: str = "remixsid",
    value: str = "test-session",
    domain: str = ".vk.ru",
) -> dict[str, object]:
    return {
        "domain": domain,
        "expirationDate": 2_000_000_000.5,
        "hostOnly": False,
        "httpOnly": True,
        "name": name,
        "path": "/",
        "sameSite": "no_restriction",
        "secure": True,
        "session": False,
        "value": value,
    }


def test_loads_browser_list_and_normalizes_cookie_records(tmp_path: Path) -> None:
    source = tmp_path / "browser-cookies.json"
    write_export(source, [browser_cookie(), browser_cookie(name="remixlang", value="3")])

    records = load_browser_cookies(source)

    assert [record["name"] for record in records] == ["remixsid", "remixlang"]
    assert records[0]["domain"] == ".vk.ru"
    assert records[0]["expires"] == 2_000_000_000
    assert records[0]["secure"] is True
    assert records[0]["rest"] == {"HttpOnly": True}


def test_loads_wrapped_playwright_or_internal_cookie_object(tmp_path: Path) -> None:
    source = tmp_path / "storage-state.json"
    record = browser_cookie(domain="vk.ru")
    record.pop("expirationDate")
    record["expires"] = -1
    write_export(source, {"cookies": [record], "origins": []})

    records = load_browser_cookies(source)

    assert records[0]["domain"] == "vk.ru"
    assert records[0]["expires"] is None


@pytest.mark.parametrize("domain", ["evil.example", "vk.ru.evil.example", "..vk.ru"])
def test_rejects_non_vk_or_malformed_cookie_domains(tmp_path: Path, domain: str) -> None:
    source = tmp_path / "cookies.json"
    write_export(source, [browser_cookie(domain=domain)])

    with pytest.raises(SessionDataError, match="outside VK"):
        load_browser_cookies(source)


def test_requires_a_web_session_cookie(tmp_path: Path) -> None:
    source = tmp_path / "cookies.json"
    write_export(source, [browser_cookie(name="remixlang", value="3")])

    with pytest.raises(SessionDataError, match="session cookie"):
        load_browser_cookies(source)


def test_manager_imports_atomically_with_private_permissions(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path / "data")
    profiles.create("owner")
    source = tmp_path / "cookies.json"
    write_export(source, [browser_cookie()])

    count = CookieAuthManager(profiles).import_cookies("owner", source)

    destination = profiles.paths("owner").cookies
    assert count == 1
    assert json.loads(destination.read_text(encoding="utf-8"))["cookies"][0]["name"] == "remixsid"
    if os.name != "nt":
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600


def test_manager_refuses_to_replace_existing_session(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path / "data")
    profiles.create("owner")
    destination = profiles.paths("owner").cookies
    destination.write_text('{"cookies": []}', encoding="utf-8")
    source = tmp_path / "cookies.json"
    write_export(source, [browser_cookie()])

    with pytest.raises(SessionDataError, match="--replace"):
        CookieAuthManager(profiles).import_cookies("owner", source)

    assert destination.read_text(encoding="utf-8") == '{"cookies": []}'
