from __future__ import annotations

from typing import Any

from vk_api.audio import VkAudio

from vk_ai.auth.cookie_login import CookieOnlyVkApi


class KnownOwnerApi:
    """Supply ``users.get`` locally so ``VkAudio`` never needs an API token."""

    def __init__(self, api: CookieOnlyVkApi, owner_id: int) -> None:
        self._api = api
        self._owner_id = owner_id

    def method(self, name: str, *_args: Any, **_kwargs: Any) -> list[dict[str, int]]:
        if name != "users.get":
            raise RuntimeError("The cookie audio adapter cannot call official VK API methods.")
        return [{"id": self._owner_id}]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._api, name)


def build_audio_adapter(api: CookieOnlyVkApi, owner_id: int) -> VkAudio:
    return VkAudio(KnownOwnerApi(api, owner_id), convert_m3u8_links=True)
