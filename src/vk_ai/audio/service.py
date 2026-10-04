from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from itertools import islice
from typing import Any, Protocol

import requests
from vk_api import exceptions as vk_exceptions

from vk_ai.account.identity import parse_feed_identity
from vk_ai.audio.adapter import build_audio_adapter
from vk_ai.audio.models import AudioAlbum, AudioTrack
from vk_ai.auth.cookie_login import CookieOnlyVkApi, build_cookie_api, restore_saved_cookies
from vk_ai.exceptions import (
    ActionNotAvailableError,
    IdentityMismatchError,
    SessionDataError,
    VKAIError,
)
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.manager import ProfileManager


class AudioAdapter(Protocol):
    def get_iter(
        self, owner_id: int | None = None, *, offset: int = 0, **kwargs: Any
    ) -> Iterable[dict[str, Any]]: ...

    def search(self, query: str, count: int = 100, offset: int = 0) -> Iterable[dict[str, Any]]: ...

    def get_albums_iter(
        self, owner_id: int | None = None, *, offset: int = 0
    ) -> Iterable[dict[str, Any]]: ...

    def get_audio_by_id(self, owner_id: int, audio_id: int) -> dict[str, Any] | list[Any]: ...

    def get_post_audio(self, owner_id: int, post_id: int) -> Iterable[dict[str, Any]]: ...

    def get_popular_iter(self, offset: int = 0) -> Iterable[dict[str, Any]]: ...


# What a changed VK page layout raises inside the scrapers.
READ_ERRORS = (KeyError, TypeError, ValueError, IndexError, AttributeError)

ApiFactory = Callable[..., CookieOnlyVkApi]
AudioFactory = Callable[[CookieOnlyVkApi, int], AudioAdapter]


class CookieAudioService:
    def __init__(
        self,
        profiles: ProfileManager,
        *,
        api_factory: ApiFactory = build_cookie_api,
        audio_factory: AudioFactory = build_audio_adapter,
    ) -> None:
        self.profiles = profiles
        self._api_factory = api_factory
        self._audio_factory = audio_factory

    @staticmethod
    def _validate_window(limit: int, offset: int) -> None:
        if not 1 <= limit <= 100:
            raise VKAIError("Audio limit must be between 1 and 100.")
        if not 0 <= offset <= 5000:
            raise VKAIError("Audio offset must be between 0 and 5000.")

    def _build_session(self, profile: str) -> tuple[CookieOnlyVkApi, int]:
        paths = self.profiles.paths(profile)
        metadata = self.profiles.get(profile)
        api = self._api_factory(
            login=metadata.login_hint or "saved-session",
            password=None,
            cookie_file=str(paths.cookies),
            identity=metadata.device,
        )
        restore_saved_cookies(api)
        response = api.http.get("https://vk.ru/feed2.php", allow_redirects=False, timeout=30)
        owner_id = parse_feed_identity(response)
        if metadata.owner_id is not None and metadata.owner_id != owner_id:
            raise IdentityMismatchError(
                "The saved session belongs to a different VK account than this profile owns."
            )
        if metadata.owner_id is None:
            self.profiles.save(metadata.model_copy(update={"owner_id": owner_id}))
        return api, owner_id

    @contextmanager
    def _reading(self, profile: str, message: str) -> Iterator[AudioAdapter]:
        """Hold the profile and map scraper failures to errors that point at the cause.

        A markup change or a private list is not a reason to log in again, so these are
        not authentication errors.
        """
        paths = self.profiles.paths(profile)
        try:
            with profile_lock(paths.lock):
                api, current_owner_id = self._build_session(profile)
                yield self._audio_factory(api, current_owner_id)
        except VKAIError:
            raise
        except StopIteration as exc:
            # vk_api's lookup calls next() and lets an empty result escape as this.
            raise ActionNotAvailableError("The requested VK audio was not found.") from exc
        except vk_exceptions.AccessDenied as exc:
            raise ActionNotAvailableError(
                "This VK audio is not accessible to the account."
            ) from exc
        except (*READ_ERRORS, requests.RequestException, vk_exceptions.VkApiError) as exc:
            raise SessionDataError(message) from exc

    def list_tracks(
        self,
        profile: str,
        *,
        owner_id: int | None = None,
        limit: int = 20,
        offset: int = 0,
        include_url: bool = False,
    ) -> list[AudioTrack]:
        self._validate_window(limit, offset)
        with self._reading(profile, "VK audio could not be read.") as adapter:
            records = islice(adapter.get_iter(owner_id=owner_id, offset=offset), limit)
            return self._tracks(records, include_url=include_url)

    def search(
        self,
        profile: str,
        query: str,
        *,
        limit: int = 20,
        offset: int = 0,
        include_url: bool = False,
    ) -> list[AudioTrack]:
        self._validate_window(limit, offset)
        if not query.strip() or len(query) > 256:
            raise VKAIError("Audio search query must contain 1-256 characters.")
        with self._reading(profile, "VK audio could not be read.") as adapter:
            return self._tracks(
                adapter.search(query, count=limit, offset=offset),
                include_url=include_url,
            )

    def list_albums(
        self,
        profile: str,
        *,
        owner_id: int | None = None,
        limit: int = 20,
        offset: int = 0,
        include_url: bool = False,
    ) -> list[AudioAlbum]:
        self._validate_window(limit, offset)
        with self._reading(profile, "VK audio albums could not be read.") as adapter:
            records = islice(adapter.get_albums_iter(owner_id, offset=offset), limit)
            return [AudioAlbum.from_web(dict(item), include_url=include_url) for item in records]

    def get_track(
        self,
        profile: str,
        owner_id: int,
        audio_id: int,
        *,
        include_url: bool = False,
    ) -> AudioTrack:
        with self._reading(profile, "The VK audio track could not be read.") as adapter:
            record = adapter.get_audio_by_id(owner_id, audio_id)
            if not isinstance(record, dict):
                raise ActionNotAvailableError("The requested VK audio track was not found.")
            return AudioTrack.from_web(record, include_url=include_url)

    def from_post(
        self,
        profile: str,
        owner_id: int,
        post_id: int,
        *,
        limit: int = 20,
        include_url: bool = False,
    ) -> list[AudioTrack]:
        self._validate_window(limit, 0)
        with self._reading(profile, "VK post audio could not be read.") as adapter:
            records = islice(adapter.get_post_audio(owner_id, post_id), limit)
            return self._tracks(records, include_url=include_url)

    def popular(
        self,
        profile: str,
        *,
        limit: int = 20,
        offset: int = 0,
        include_url: bool = False,
    ) -> list[AudioTrack]:
        self._validate_window(limit, offset)
        with self._reading(profile, "Popular VK audio could not be read.") as adapter:
            records = islice(adapter.get_popular_iter(offset=offset), limit)
            return self._tracks(records, include_url=include_url)

    @staticmethod
    def _tracks(records: Iterable[dict[str, Any]], *, include_url: bool) -> list[AudioTrack]:
        try:
            return [AudioTrack.from_web(dict(item), include_url=include_url) for item in records]
        except vk_exceptions.AccessDenied as exc:
            raise ActionNotAvailableError(
                "This VK audio is not accessible to the account."
            ) from exc
        except READ_ERRORS as exc:
            raise SessionDataError("VK audio could not be read.") from exc
