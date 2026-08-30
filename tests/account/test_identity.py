from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from vk_ai.account.identity import parse_feed_identity
from vk_ai.account.service import AccountService
from vk_ai.exceptions import AuthenticationError, SessionDataError
from vk_ai.profiles.manager import ProfileManager


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code

    def json(self) -> Any:
        return self.payload


def test_feed_identity_extracts_authenticated_user() -> None:
    assert parse_feed_identity(FakeResponse({"user": {"id": 12345}})) == 12345


def test_feed_identity_rejects_logged_out_session() -> None:
    with pytest.raises(AuthenticationError, match="logged out"):
        parse_feed_identity(FakeResponse({"user": {"id": -1}}))


@pytest.mark.parametrize(
    "payload",
    [{}, {"user": {}}, {"user": {"id": "123"}}, {"user": {"id": True}}, []],
)
def test_feed_identity_rejects_unknown_shapes(payload: Any) -> None:
    with pytest.raises(SessionDataError):
        parse_feed_identity(FakeResponse(payload))


def test_whoami_persists_owner_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")

    class FakeClient:
        def __init__(self, _cookie_file: Path, **_kwargs: Any) -> None:
            pass

        def request(self, method: str, path: str) -> FakeResponse:
            assert (method, path) == ("GET", "/feed2.php")
            return FakeResponse({"user": {"id": 777}})

    monkeypatch.setattr("vk_ai.account.service.VKWebClient", FakeClient)

    identity = AccountService(profiles).whoami("owner")

    assert identity.user_id == 777
    assert profiles.get("owner").owner_id == 777
