from __future__ import annotations

from pathlib import Path

import pytest
import requests

from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.exceptions import UnsafeRedirectError
from vk_ai.web.client import VKWebClient
from vk_ai.web.response import parse_al_response


class FakeSession:
    def __init__(self, responses: list[requests.Response]) -> None:
        self.responses = responses
        self.headers: dict[str, str] = {}
        self.cookies = requests.cookies.RequestsCookieJar()
        self.calls: list[tuple[str, str]] = []

    def request(self, method: str, url: str, **_kwargs: object) -> requests.Response:
        self.calls.append((method, url))
        return self.responses.pop(0)


def cookie_file(tmp_path: Path) -> Path:
    path = tmp_path / "cookies.json"
    store = SecureCookieConfig("profile", filename=str(path))
    store.cookies = [{"name": "remixsid", "value": "secret", "domain": ".vk.ru", "path": "/"}]
    store.save()
    return path


def response(status: int, *, location: str | None = None) -> requests.Response:
    value = requests.Response()
    value.status_code = status
    if location:
        value.headers["Location"] = location
    return value


def test_web_client_accepts_vk_redirect(tmp_path: Path) -> None:
    session = FakeSession([response(302, location="https://www.vk.ru/feed"), response(200)])
    client = VKWebClient(cookie_file(tmp_path), session=session)  # type: ignore[arg-type]

    result = client.request("GET", "/")

    assert result.status_code == 200
    assert session.calls == [("GET", "https://vk.ru/"), ("GET", "https://www.vk.ru/feed")]


def test_web_client_rejects_cross_origin_redirect(tmp_path: Path) -> None:
    session = FakeSession([response(302, location="https://attacker.example/steal")])
    client = VKWebClient(cookie_file(tmp_path), session=session)  # type: ignore[arg-type]

    with pytest.raises(UnsafeRedirectError):
        client.request("GET", "/")

    assert len(session.calls) == 1


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('{"ok": true}', {"ok": True}),
        ('<!--{"payload": [1, 2]}-->', {"payload": [1, 2]}),
        ('0<!>ignored<!>{"value": 3}', {"value": 3}),
    ],
)
def test_parse_al_response(body: str, expected: object) -> None:
    assert parse_al_response(body) == expected
