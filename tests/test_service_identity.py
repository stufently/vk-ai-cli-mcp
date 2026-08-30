from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, ClassVar

from vk_ai.account.service import AccountService
from vk_ai.audio.service import CookieAudioService
from vk_ai.profiles.manager import ProfileManager
from vk_ai.social.service import SocialService


class SpyClient:
    seen: ClassVar[list[Any]] = []

    def __init__(self, path: Path, **kwargs: Any) -> None:
        SpyClient.seen.append(kwargs.get("identity"))
        self.path = path

    def request(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("stop here; construction is what this test checks")


def profiles_with_session(tmp_path: Path) -> ProfileManager:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    profiles.paths("owner").cookies.write_text(
        '{"schema_version": 1, "cookies": []}', encoding="utf-8"
    )
    return profiles


def test_account_service_uses_the_profile_device_identity(tmp_path: Path) -> None:
    SpyClient.seen = []
    profiles = profiles_with_session(tmp_path)

    with contextlib.suppress(RuntimeError):
        AccountService(profiles, client_factory=SpyClient).whoami("owner")

    assert SpyClient.seen == [profiles.get("owner").device]


def test_social_service_uses_the_profile_device_identity(tmp_path: Path) -> None:
    SpyClient.seen = []
    profiles = profiles_with_session(tmp_path)

    with contextlib.suppress(RuntimeError):
        SocialService(profiles, client_factory=SpyClient).conversations("owner", limit=5)

    assert SpyClient.seen == [profiles.get("owner").device]


def test_audio_service_uses_the_profile_device_identity(tmp_path: Path) -> None:
    seen: list[Any] = []
    profiles = profiles_with_session(tmp_path)

    def factory(**kwargs: Any) -> Any:
        seen.append(kwargs.get("identity"))
        raise RuntimeError("stop here; construction is what this test checks")

    with contextlib.suppress(RuntimeError):
        CookieAudioService(profiles, api_factory=factory).list_tracks("owner")

    assert seen == [profiles.get("owner").device]
