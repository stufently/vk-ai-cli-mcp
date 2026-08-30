from __future__ import annotations

from collections.abc import Callable

import requests

from vk_ai.account.identity import parse_feed_identity
from vk_ai.account.models import AccountIdentity
from vk_ai.exceptions import SessionDataError
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.manager import ProfileManager
from vk_ai.web.client import VKWebClient


class AccountService:
    def __init__(
        self,
        profiles: ProfileManager,
        *,
        client_factory: Callable[..., VKWebClient] | None = None,
    ) -> None:
        self.profiles = profiles
        self._client_factory = client_factory

    def whoami(self, profile: str) -> AccountIdentity:
        paths = self.profiles.paths(profile)
        metadata = self.profiles.get(profile)
        with profile_lock(paths.lock):
            factory = self._client_factory or VKWebClient
            client = factory(paths.cookies, identity=metadata.device)
            try:
                response = client.request("GET", "/feed2.php")
            except requests.RequestException as exc:
                raise SessionDataError("VK account identity could not be read.") from exc
            user_id = parse_feed_identity(response)
            if metadata.owner_id != user_id:
                self.profiles.save(metadata.model_copy(update={"owner_id": user_id}))
        return AccountIdentity(profile=profile, user_id=user_id)
