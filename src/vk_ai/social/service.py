from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import requests

from vk_ai.account.identity import parse_feed_identity
from vk_ai.exceptions import IdentityMismatchError, VKAIError
from vk_ai.identity import DeviceIdentity
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.manager import ProfileManager
from vk_ai.social.mobile import MobileVKActions
from vk_ai.social.models import (
    ActionPreview,
    ActionResult,
    Conversation,
    FriendRequest,
    GroupSummary,
    MessageHistory,
    ReactionState,
    WallPost,
)
from vk_ai.web.client import VKWebClient

GROUP_RE = re.compile(r"^(?:club|public|event)?\d+$|^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
# Mobile pages that act on the session itself must never be opened as a "group".
RESERVED_PATHS = frozenset({"login", "logout", "mail", "feed", "settings", "friends", "im", "id"})
ClientFactory = Callable[..., VKWebClient]
ActionFactory = Callable[[VKWebClient], MobileVKActions]


def _client(path: Path, *, identity: DeviceIdentity | None = None) -> VKWebClient:
    return VKWebClient(path, base_url="https://m.vk.ru/", identity=identity)


class SocialService:
    def __init__(
        self,
        profiles: ProfileManager,
        *,
        client_factory: ClientFactory = _client,
        action_factory: ActionFactory = MobileVKActions,
    ) -> None:
        self.profiles = profiles
        self._client_factory = client_factory
        self._action_factory = action_factory

    @staticmethod
    def _limit(limit: int) -> None:
        if not 1 <= limit <= 100:
            raise VKAIError("Limit must be between 1 and 100.")

    @staticmethod
    def _message(value: str, *, maximum: int) -> str:
        if not value.strip() or len(value) > maximum:
            raise VKAIError(f"Text must contain 1-{maximum} characters.")
        return value

    @staticmethod
    def _group(value: str) -> str:
        group = value
        for prefix in (
            "https://m.vk.ru/",
            "https://m.vk.com/",
            "https://vk.ru/",
            "https://vk.com/",
        ):
            group = group.removeprefix(prefix)
        group = group.strip("/")
        if not GROUP_RE.fullmatch(group) or group.casefold() in RESERVED_PATHS:
            raise VKAIError("Group must be a VK numeric ID, screen name, or profile URL.")
        return group

    @contextmanager
    def _actions(self, profile: str) -> Iterator[tuple[MobileVKActions, int]]:
        paths = self.profiles.paths(profile)
        metadata = self.profiles.get(profile)
        with profile_lock(paths.lock):
            client = self._client_factory(paths.cookies, identity=metadata.device)
            try:
                identity_response = client.request("GET", "https://vk.ru/feed2.php")
                owner_id = parse_feed_identity(identity_response)
            except requests.RequestException as exc:
                raise VKAIError("VK session identity could not be checked.") from exc
            if metadata.owner_id is not None and metadata.owner_id != owner_id:
                raise IdentityMismatchError(
                    "The saved session belongs to a different VK account; write action blocked."
                )
            if metadata.owner_id is None:
                self.profiles.save(metadata.model_copy(update={"owner_id": owner_id}))
            yield self._action_factory(client), owner_id

    def conversations(self, profile: str, *, limit: int = 20) -> list[Conversation]:
        self._limit(limit)
        with self._actions(profile) as (actions, _):
            records = actions.conversations(limit)
            return [Conversation(peer_id=p, title=t, preview=v) for p, t, v in records]

    def message_history(self, profile: str, peer_id: int, *, limit: int = 20) -> MessageHistory:
        self._limit(limit)
        with self._actions(profile) as (actions, _):
            return MessageHistory(peer_id=peer_id, text=actions.message_history(peer_id, limit))

    def send_message(
        self, profile: str, peer_id: int, message: str, *, confirm: bool
    ) -> ActionPreview | ActionResult:
        value = self._message(message, maximum=4096)
        target = f"peer:{peer_id}"
        if not confirm:
            return ActionPreview(profile=profile, action="messages.send", target=target)
        with self._actions(profile) as (actions, _):
            actions.send_message(peer_id, value)
        return ActionResult(profile=profile, action="messages.send", target=target, changed=True)

    def wall_post(
        self, profile: str, message: str, *, confirm: bool
    ) -> ActionPreview | ActionResult:
        value = self._message(message, maximum=16384)
        target = "own-wall"
        if not confirm:
            return ActionPreview(profile=profile, action="wall.post", target=target)
        with self._actions(profile) as (actions, owner_id):
            actions.wall_post(owner_id, value)
        return ActionResult(profile=profile, action="wall.post", target=target, changed=True)

    def wall_posts(
        self, profile: str, *, owner_id: int | None = None, limit: int = 20
    ) -> list[WallPost]:
        self._limit(limit)
        with self._actions(profile) as (actions, current_owner_id):
            target_owner = current_owner_id if owner_id is None else owner_id
            records = actions.wall_posts(target_owner, limit)
        return [
            WallPost(owner_id=target_owner, post_id=post_id, text=text) for post_id, text in records
        ]

    def wall_delete(
        self, profile: str, owner_id: int, post_id: int, *, confirm: bool
    ) -> ActionPreview | ActionResult:
        target = f"wall:{owner_id}_{post_id}"
        if not confirm:
            return ActionPreview(profile=profile, action="wall.delete", target=target)
        with self._actions(profile) as (actions, current_owner_id):
            if owner_id != current_owner_id:
                raise IdentityMismatchError(
                    "Only posts on the authenticated account's wall may be deleted."
                )
            actions.wall_delete(owner_id, post_id)
        return ActionResult(profile=profile, action="wall.delete", target=target, changed=True)

    def set_reaction(
        self, profile: str, owner_id: int, post_id: int, liked: bool, *, confirm: bool
    ) -> ActionPreview | ActionResult:
        action = "reactions.like" if liked else "reactions.unlike"
        target = f"wall:{owner_id}_{post_id}"
        if not confirm:
            return ActionPreview(profile=profile, action=action, target=target)
        with self._actions(profile) as (actions, _):
            changed = actions.set_reaction(owner_id, post_id, liked)
        return ActionResult(profile=profile, action=action, target=target, changed=changed)

    def reaction_state(self, profile: str, owner_id: int, post_id: int) -> ReactionState:
        with self._actions(profile) as (actions, _):
            liked = actions.reaction_state(owner_id, post_id)
        return ReactionState(owner_id=owner_id, post_id=post_id, liked=liked)

    def friend_requests(self, profile: str, *, limit: int = 20) -> list[FriendRequest]:
        self._limit(limit)
        with self._actions(profile) as (actions, _):
            return [FriendRequest(user_id=i, name=n) for i, n in actions.friend_requests(limit)]

    def respond_friend(
        self, profile: str, user_id: int, accept: bool, *, confirm: bool
    ) -> ActionPreview | ActionResult:
        action = "friends.accept" if accept else "friends.decline"
        target = f"user:{user_id}"
        if not confirm:
            return ActionPreview(profile=profile, action=action, target=target)
        with self._actions(profile) as (actions, _):
            actions.respond_friend(user_id, accept)
        return ActionResult(profile=profile, action=action, target=target, changed=True)

    def group_summary(self, profile: str, group: str) -> GroupSummary:
        target = self._group(group)
        with self._actions(profile) as (actions, _):
            title, is_member = actions.group_summary(target)
        return GroupSummary(group=target, title=title, is_member=is_member)

    def set_group_membership(
        self, profile: str, group: str, joined: bool, *, confirm: bool
    ) -> ActionPreview | ActionResult:
        target_group = self._group(group)
        action = "groups.join" if joined else "groups.leave"
        target = f"group:{target_group}"
        if not confirm:
            return ActionPreview(profile=profile, action=action, target=target)
        with self._actions(profile) as (actions, _):
            changed = actions.set_group_membership(target_group, joined)
        return ActionResult(profile=profile, action=action, target=target, changed=changed)
