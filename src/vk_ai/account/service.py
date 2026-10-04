from __future__ import annotations

from collections.abc import Callable

import requests

from vk_ai.account.identity import parse_feed_identity
from vk_ai.account.models import AccountIdentity
from vk_ai.exceptions import IdentityMismatchError, SessionDataError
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
        self.profiles.get(profile)
        with profile_lock(paths.lock):
            metadata = self.profiles.get(profile)
            factory = self._client_factory or VKWebClient
            client = factory(paths.cookies, identity=metadata.device)
            try:
                response = client.request("GET", "/feed2.php")
            except requests.RequestException as exc:
                raise SessionDataError("VK account identity could not be read.") from exc
            user_id = parse_feed_identity(response)
            if metadata.owner_id is not None and metadata.owner_id != user_id:
                raise IdentityMismatchError(
                    "The saved session belongs to a different VK account than this profile owns."
                )
            if metadata.owner_id is None:
                self.profiles.save(metadata.model_copy(update={"owner_id": user_id}))
        return AccountIdentity(profile=profile, user_id=user_id)
