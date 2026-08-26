from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from vk_ai.exceptions import InvalidProfileNameError, ProfileLockedError
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.manager import ProfileManager


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_create_and_list_profile_with_secure_permissions(tmp_path: Path) -> None:
    data_dir = tmp_path / "app-data"
    manager = ProfileManager(data_dir)

    profile = manager.create("personal", login_hint="login@example.test")

    paths = manager.paths("personal")
    assert profile.slug == "personal"
    assert manager.get("personal").login_hint == "login@example.test"
    assert [item.slug for item in manager.list()] == ["personal"]
    if os.name != "nt":
        assert mode(data_dir) == 0o700
        assert mode(manager.profiles_dir) == 0o700
        assert mode(paths.directory) == 0o700
        assert mode(paths.metadata) == 0o600


@pytest.mark.parametrize(
    "slug",
    ["../escape", "a/../../b", "..", ".hidden..name", "with space", ""],
)
def test_rejects_unsafe_profile_names(tmp_path: Path, slug: str) -> None:
    manager = ProfileManager(tmp_path)
    with pytest.raises(InvalidProfileNameError):
        manager.paths(slug)


def test_profile_lock_fails_closed_on_contention(tmp_path: Path) -> None:
    lock_path = tmp_path / "profile.lock"
    with profile_lock(lock_path), pytest.raises(ProfileLockedError), profile_lock(lock_path):
        pass


def test_remove_deletes_only_selected_profile(tmp_path: Path) -> None:
    manager = ProfileManager(tmp_path)
    manager.create("one")
    manager.create("two")

    manager.remove("one")

    assert not manager.paths("one").directory.exists()
    assert manager.paths("two").directory.exists()
