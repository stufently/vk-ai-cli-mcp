from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from vk_ai.exceptions import IdentityMismatchError, VKAIError
from vk_ai.profiles.manager import ProfileManager
from vk_ai.social.service import SocialService


class IdentityResponse:
    status_code = 200

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id

    def json(self) -> dict[str, dict[str, int]]:
        return {"user": {"id": self.user_id}}


class FakeClient:
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id

    def request(self, method: str, path: str) -> IdentityResponse:
        assert (method, path) == ("GET", "https://vk.ru/feed2.php")
        return IdentityResponse(self.user_id)


class FakeActions:
    def __init__(self, _client: Any) -> None:
        pass

    def send_message(self, peer_id: int, message: str) -> None:
        assert (peer_id, message) == (42, "hello")

    def conversations(self, limit: int) -> list[tuple[int, str, str]]:
        assert limit == 5
        return [(42, "Alice", "hi")]

    def message_history(self, peer_id: int, limit: int) -> list[str]:
        assert (peer_id, limit) == (42, 5)
        return ["hi"]

    def wall_posts(self, owner_id: int, limit: int) -> list[tuple[int, str]]:
        assert (owner_id, limit) == (777, 5)
        return [(9, "post")]

    def wall_post(self, owner_id: int, message: str) -> None:
        assert (owner_id, message) == (777, "post")

    def wall_delete(self, owner_id: int, post_id: int) -> None:
        assert (owner_id, post_id) == (777, 9)

    def reaction_state(self, owner_id: int, post_id: int) -> bool:
        assert (owner_id, post_id) == (1, 2)
        return True

    def set_reaction(self, owner_id: int, post_id: int, liked: bool) -> bool:
        assert (owner_id, post_id, liked) == (1, 2, False)
        return True

    def friend_requests(self, limit: int) -> list[tuple[int, str]]:
        assert limit == 5
        return [(100, "Bob")]

    def respond_friend(self, user_id: int, accept: bool) -> None:
        assert (user_id, accept) == (100, True)

    def group_summary(self, group: str) -> tuple[str, bool]:
        assert group == "club1"
        return "Group", False

    def set_group_membership(self, group: str, joined: bool) -> bool:
        assert (group, joined) == ("club1", True)
        return True


def test_preview_requires_no_profile_or_network(tmp_path: Path) -> None:
    result = SocialService(ProfileManager(tmp_path)).send_message(
        "missing", 42, "hello", confirm=False
    )

    assert result.model_dump(mode="json") == {
        "profile": "missing",
        "action": "messages.send",
        "target": "peer:42",
        "confirmed": False,
    }


def test_confirmed_write_persists_and_checks_account_identity(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    service = SocialService(
        profiles,
        client_factory=lambda _path, **_kwargs: FakeClient(777),  # type: ignore[arg-type]
        action_factory=FakeActions,  # type: ignore[arg-type]
    )

    result = service.send_message("owner", 42, "hello", confirm=True)

    assert result.changed is True  # type: ignore[union-attr]
    assert profiles.get("owner").owner_id == 777


def test_social_service_covers_basic_read_and_write_actions(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    service = SocialService(
        profiles,
        client_factory=lambda _path, **_kwargs: FakeClient(777),  # type: ignore[arg-type]
        action_factory=FakeActions,  # type: ignore[arg-type]
    )

    assert service.conversations("owner", limit=5)[0].peer_id == 42
    assert service.message_history("owner", 42, limit=5).text == ["hi"]
    assert service.wall_posts("owner", limit=5)[0].post_id == 9
    assert service.wall_post("owner", "post", confirm=True).changed is True
    assert service.wall_delete("owner", 777, 9, confirm=True).changed is True
    assert service.reaction_state("owner", 1, 2).liked is True
    assert service.set_reaction("owner", 1, 2, False, confirm=True).changed is True
    assert service.friend_requests("owner", limit=5)[0].user_id == 100
    assert service.respond_friend("owner", 100, True, confirm=True).changed is True
    assert service.group_summary("owner", "https://vk.ru/club1").title == "Group"
    assert service.set_group_membership("owner", "club1", True, confirm=True).changed is True


def test_confirmed_write_blocks_identity_mismatch(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    metadata = profiles.create("owner")
    profiles.save(metadata.model_copy(update={"owner_id": 123}))
    service = SocialService(
        profiles,
        client_factory=lambda _path, **_kwargs: FakeClient(777),  # type: ignore[arg-type]
        action_factory=FakeActions,  # type: ignore[arg-type]
    )

    with pytest.raises(IdentityMismatchError, match="different VK account"):
        service.send_message("owner", 42, "hello", confirm=True)


@pytest.mark.parametrize("message", ["", "x" * 4097])
def test_message_validation_happens_before_preview(tmp_path: Path, message: str) -> None:
    with pytest.raises(VKAIError, match="1-4096"):
        SocialService(ProfileManager(tmp_path)).send_message("missing", 42, message, confirm=False)
