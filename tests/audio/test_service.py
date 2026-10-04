from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import requests

from vk_ai.audio.service import CookieAudioService
from vk_ai.auth.cookie_store import SecureCookieConfig
from vk_ai.exceptions import IdentityMismatchError, VKAIError
from vk_ai.profiles.manager import ProfileManager

TRACKS = [
    {
        "id": index,
        "owner_id": 42,
        "artist": f"Artist {index}",
        "title": f"Track {index}",
        "duration": 60 + index,
        "url": f"https://audio.example/{index}",
        "track_covers": [],
    }
    for index in range(5)
]


class FakeResponse:
    status_code = 200

    def json(self) -> dict[str, dict[str, int]]:
        return {"user": {"id": 42}}


class FakeHttp:
    def __init__(self) -> None:
        self.cookies = requests.cookies.RequestsCookieJar()
        self.urls: list[str] = []

    def get(self, url: str, **_kwargs: object) -> FakeResponse:
        self.urls.append(url)
        return FakeResponse()


class FakeApi:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.storage = SecureCookieConfig("saved", filename=str(kwargs["cookie_file"]))
        self.http = FakeHttp()


class FakeAudio:
    def get_iter(
        self, owner_id: int | None = None, *, offset: int = 0, **_kwargs: Any
    ) -> list[dict[str, Any]]:
        assert owner_id in {None, 99}
        return TRACKS[offset:]

    def search(self, query: str, count: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        assert query == "query"
        return TRACKS[offset : offset + count]

    def get_albums_iter(
        self, owner_id: int | None = None, *, offset: int = 0
    ) -> list[dict[str, Any]]:
        return [
            {
                "id": index,
                "owner_id": owner_id or 42,
                "title": f"Album {index}",
                "artist": "Artist",
                "plays": 10,
                "url": "https://m.vk.ru/album",
            }
            for index in range(offset, 5)
        ]

    def get_audio_by_id(self, owner_id: int, audio_id: int) -> dict[str, Any]:
        return {**TRACKS[0], "owner_id": owner_id, "id": audio_id}

    def get_post_audio(self, owner_id: int, post_id: int) -> list[dict[str, Any]]:
        assert (owner_id, post_id) == (-100, 55)
        return TRACKS

    def get_popular_iter(self, offset: int = 0) -> list[dict[str, Any]]:
        return TRACKS[offset:]


def service(tmp_path: Path) -> tuple[CookieAudioService, ProfileManager, list[FakeApi]]:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner", login_hint="owner@example.test")
    store = SecureCookieConfig("owner", filename=str(profiles.paths("owner").cookies))
    store.cookies = []
    store.save()
    instances: list[FakeApi] = []

    def api_factory(**kwargs: object) -> FakeApi:
        api = FakeApi(**kwargs)
        instances.append(api)
        return api

    value = CookieAudioService(
        profiles,
        api_factory=api_factory,  # type: ignore[arg-type]
        audio_factory=lambda _api, _owner_id: FakeAudio(),
    )
    return value, profiles, instances


def test_list_tracks_uses_cookie_identity_and_omits_urls_by_default(tmp_path: Path) -> None:
    audio, profiles, instances = service(tmp_path)

    tracks = audio.list_tracks("owner", owner_id=99, limit=2, offset=1)

    assert [item.id for item in tracks] == [1, 2]
    assert all(item.url is None for item in tracks)
    assert profiles.get("owner").owner_id == 42
    assert instances[0].kwargs["password"] is None
    assert instances[0].http.urls == ["https://vk.ru/feed2.php"]


def test_search_can_include_stream_urls_on_explicit_request(tmp_path: Path) -> None:
    audio, _profiles, _instances = service(tmp_path)

    tracks = audio.search("owner", "query", limit=1, offset=2, include_url=True)

    assert tracks[0].id == 2
    assert tracks[0].url == "https://audio.example/2"


def test_album_urls_are_omitted_by_default(tmp_path: Path) -> None:
    audio, _profiles, _instances = service(tmp_path)

    albums = audio.list_albums("owner", limit=1)

    assert albums[0].title == "Album 0"
    assert albums[0].url is None


def test_album_offset_is_delegated_without_client_side_discard(tmp_path: Path) -> None:
    audio, _profiles, _instances = service(tmp_path)

    albums = audio.list_albums("owner", limit=1, offset=3)

    assert albums[0].id == 3


def test_get_track_uses_typed_ids_and_omits_url(tmp_path: Path) -> None:
    audio, _profiles, _instances = service(tmp_path)

    track = audio.get_track("owner", 99, 123)

    assert (track.owner_id, track.id) == (99, 123)
    assert track.url is None


def test_audio_from_post_is_bounded(tmp_path: Path) -> None:
    audio, _profiles, _instances = service(tmp_path)

    tracks = audio.from_post("owner", -100, 55, limit=2)

    assert [track.id for track in tracks] == [0, 1]


def test_popular_applies_offset_and_limit(tmp_path: Path) -> None:
    audio, _profiles, _instances = service(tmp_path)

    tracks = audio.popular("owner", offset=1, limit=2)

    assert [track.id for track in tracks] == [1, 2]


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (101, 0), (1, -1), (1, 5001)])
def test_audio_window_is_bounded(tmp_path: Path, limit: int, offset: int) -> None:
    audio, _profiles, instances = service(tmp_path)

    with pytest.raises(VKAIError):
        audio.list_tracks("owner", limit=limit, offset=offset)

    assert instances == []


def test_empty_search_is_rejected_before_network(tmp_path: Path) -> None:
    audio, _profiles, instances = service(tmp_path)

    with pytest.raises(VKAIError, match="query"):
        audio.search("owner", "   ")

    assert instances == []


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("list_tracks", ()),
        ("search", ("query",)),
        ("list_albums", ()),
        ("get_track", (99, 123)),
        ("from_post", (-100, 55)),
        ("popular", ()),
    ],
)
def test_audio_rejects_a_different_account_without_rebinding_profile(
    tmp_path: Path, method: str, args: tuple[Any, ...]
) -> None:
    audio, profiles, _instances = service(tmp_path)
    profiles.save(profiles.get("owner").model_copy(update={"owner_id": 777}))
    original = profiles.paths("owner").metadata.read_bytes()

    with pytest.raises(IdentityMismatchError):
        getattr(audio, method)("owner", *args)

    assert profiles.paths("owner").metadata.read_bytes() == original


class BrokenAudio(FakeAudio):
    def __init__(self, error: BaseException) -> None:
        self.error = error

    def get_iter(
        self, owner_id: int | None = None, *, offset: int = 0, **_kwargs: Any
    ) -> list[dict[str, Any]]:
        raise self.error

    def get_audio_by_id(self, owner_id: int, audio_id: int) -> dict[str, Any]:
        raise self.error


def broken_service(tmp_path: Path, error: BaseException) -> CookieAudioService:
    audio, _, _ = service(tmp_path)
    audio._audio_factory = lambda _api, _owner_id: BrokenAudio(error)
    return audio


@pytest.mark.parametrize("error", [IndexError("list"), AttributeError("markup")])
def test_scraper_layout_failures_are_not_reported_as_auth_errors(
    tmp_path: Path, error: BaseException
) -> None:
    from vk_ai.exceptions import AuthenticationError, SessionDataError

    with pytest.raises(SessionDataError) as caught:
        broken_service(tmp_path, error).list_tracks("owner")

    assert not isinstance(caught.value, AuthenticationError)


def test_missing_track_is_reported_as_not_found(tmp_path: Path) -> None:
    from vk_ai.exceptions import ActionNotAvailableError

    with pytest.raises(ActionNotAvailableError, match="not found"):
        broken_service(tmp_path, StopIteration()).get_track("owner", 1, 2)


def test_private_audio_is_reported_as_not_accessible(tmp_path: Path) -> None:
    from vk_api.exceptions import AccessDenied

    from vk_ai.exceptions import ActionNotAvailableError

    with pytest.raises(ActionNotAvailableError, match="not accessible"):
        broken_service(tmp_path, AccessDenied("private")).list_tracks("owner")
