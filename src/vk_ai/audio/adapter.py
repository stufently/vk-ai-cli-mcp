from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from vk_api.audio import (
    ALBUMS_PER_USER_PAGE,
    TRACKS_PER_USER_PAGE,
    VkAudio,
    scrap_albums,
    scrap_ids,
    scrap_tracks,
)
from vk_api.exceptions import AccessDenied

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


class OffsetVkAudio(VkAudio):  # type: ignore[misc]
    """Start VK web pagination at the requested offset instead of discarding records."""

    def get_iter(
        self,
        owner_id: int | None = None,
        *,
        offset: int = 0,
    ) -> Iterator[dict[str, Any]]:
        resolved_owner_id = self.user_id if owner_id is None else owner_id
        while True:
            response = self._vk.http.post(
                "https://m.vk.ru/audio",
                data={
                    "act": "load_section",
                    "owner_id": resolved_owner_id,
                    "playlist_id": -1,
                    "offset": offset,
                    "type": "playlist",
                    "access_hash": None,
                    "is_loading_all": 1,
                },
                headers={"X-Requested-With": "XMLHttpRequest"},
                allow_redirects=False,
            ).json()
            section = response["data"][0]
            if not section:
                raise AccessDenied(
                    f"You don't have permissions to browse {resolved_owner_id}'s albums"
                )
            ids = scrap_ids(section["list"])
            if not ids:
                break
            yield from scrap_tracks(
                ids,
                self.user_id,
                self._vk.http,
                convert_m3u8_links=self.convert_m3u8_links,
            )
            if not section["hasMore"]:
                break
            offset += TRACKS_PER_USER_PAGE

    def get_albums_iter(
        self,
        owner_id: int | None = None,
        *,
        offset: int = 0,
    ) -> Iterator[dict[str, Any]]:
        resolved_owner_id = self.user_id if owner_id is None else owner_id
        while True:
            response = self._vk.http.get(
                f"https://m.vk.ru/audio?act=audio_playlists{resolved_owner_id}",
                params={"offset": offset},
                allow_redirects=False,
            )
            if not response.text:
                raise AccessDenied(
                    f"You don't have permissions to browse {resolved_owner_id}'s albums"
                )
            albums = scrap_albums(response.text)
            if not albums:
                break
            yield from albums
            offset += ALBUMS_PER_USER_PAGE


def build_audio_adapter(api: CookieOnlyVkApi, owner_id: int) -> OffsetVkAudio:
    return OffsetVkAudio(KnownOwnerApi(api, owner_id), convert_m3u8_links=True)
