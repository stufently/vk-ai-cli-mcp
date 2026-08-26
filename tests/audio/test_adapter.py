from __future__ import annotations

from typing import cast

import requests

from vk_ai.audio.adapter import KnownOwnerApi, build_audio_adapter
from vk_ai.auth.cookie_login import CookieOnlyVkApi


class FakeHttp:
    def __init__(self) -> None:
        self.cookies = requests.cookies.RequestsCookieJar()
        self.urls: list[str] = []

    def get(self, url: str, **_kwargs: object) -> object:
        self.urls.append(url)
        return object()


class FakeApi:
    def __init__(self) -> None:
        self.http = FakeHttp()


def test_known_owner_proxy_never_delegates_users_get() -> None:
    base = cast(CookieOnlyVkApi, FakeApi())
    proxy = KnownOwnerApi(base, 321)

    assert proxy.method("users.get") == [{"id": 321}]


def test_audio_adapter_initializes_without_official_api_request() -> None:
    fake = FakeApi()

    adapter = build_audio_adapter(cast(CookieOnlyVkApi, fake), 654)

    assert adapter.user_id == 654
    assert fake.http.urls == ["https://m.vk.ru/"]


def test_known_owner_proxy_rejects_other_api_methods() -> None:
    proxy = KnownOwnerApi(cast(CookieOnlyVkApi, FakeApi()), 321)

    try:
        proxy.method("messages.get")
    except RuntimeError as exc:
        assert "cannot call official VK API" in str(exc)
    else:
        raise AssertionError("An official VK API method was unexpectedly accepted")
