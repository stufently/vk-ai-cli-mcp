from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from vk_ai.account.identity import parse_feed_identity
from vk_ai.account.service import AccountService
from vk_ai.exceptions import AuthenticationError, IdentityMismatchError, SessionDataError
from vk_ai.profiles.locks import profile_lock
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


@pytest.mark.parametrize("owner_id", [123, 777])
def test_whoami_preserves_a_pinned_owner(tmp_path: Path, owner_id: int) -> None:
    profiles = ProfileManager(tmp_path)
    metadata = profiles.create("owner")
    profiles.save(metadata.model_copy(update={"owner_id": owner_id}))
    original = profiles.paths("owner").metadata.read_bytes()

    class FakeClient:
        def request(self, method: str, path: str) -> FakeResponse:
            return FakeResponse({"user": {"id": 777}})

    service = AccountService(profiles, client_factory=lambda *_a, **_k: FakeClient())
    if owner_id == 777:
        assert service.whoami("owner").user_id == 777
    else:
        with pytest.raises(IdentityMismatchError):
            service.whoami("owner")

    assert profiles.paths("owner").metadata.read_bytes() == original


def test_whoami_observes_an_owner_pinned_before_it_acquires_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles = ProfileManager(tmp_path)
    metadata = profiles.create("owner")

    @contextmanager
    def pin_before_lock(path: Path) -> Iterator[None]:
        # Another operation finishes binding the profile immediately before whoami
        # acquires its lock. Keep actual file locking and profile storage in use.
        with profile_lock(path):
            profiles.save(metadata.model_copy(update={"owner_id": 123}))
        with profile_lock(path):
            yield

    class FakeClient:
        def request(self, method: str, path: str) -> FakeResponse:
            return FakeResponse({"user": {"id": 777}})

    monkeypatch.setattr("vk_ai.account.service.profile_lock", pin_before_lock)
    service = AccountService(profiles, client_factory=lambda *_a, **_k: FakeClient())

    with pytest.raises(IdentityMismatchError):
        service.whoami("owner")

    assert profiles.get("owner").owner_id == 123
