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


def test_profile_lock_lets_threads_of_one_process_queue(tmp_path: Path) -> None:
    import threading
    import time

    lock_path = tmp_path / "profile.lock"
    order: list[str] = []

    def worker() -> None:
        with profile_lock(lock_path):
            order.append("second")

    with profile_lock(lock_path):
        thread = threading.Thread(target=worker)
        thread.start()
        time.sleep(0.2)  # the worker is now waiting, not failing
        order.append("first")
    thread.join(5)

    assert order == ["first", "second"]


def test_lock_on_a_missing_profile_does_not_create_it(tmp_path: Path) -> None:
    from vk_ai.exceptions import ProfileNotFoundError

    manager = ProfileManager(tmp_path)

    with pytest.raises(ProfileNotFoundError), profile_lock(manager.paths("ghost").lock):
        pass

    assert not manager.paths("ghost").directory.exists()
    manager.create("ghost")


def test_profile_with_unreadable_metadata_can_still_be_removed(tmp_path: Path) -> None:
    manager = ProfileManager(tmp_path)
    manager.create("broken")
    manager.paths("broken").metadata.write_text("{not json", encoding="utf-8")

    manager.remove("broken")

    assert not manager.paths("broken").directory.exists()


def test_profile_from_a_newer_schema_is_not_downgraded(tmp_path: Path) -> None:
    import json

    from vk_ai.exceptions import ProfileNotFoundError

    manager = ProfileManager(tmp_path)
    manager.create("future")
    path = manager.paths("future").metadata
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema_version"] = 99
    path.write_text(json.dumps(payload), encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(ProfileNotFoundError, match="newer"):
        manager.get("future")

    assert path.read_bytes() == before


@pytest.mark.skipif(os.name == "nt", reason="Windows only probes the lock")
def test_remove_hides_the_profile_before_deleting_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import vk_ai.profiles.manager as manager_module
    from vk_ai.exceptions import ProfileNotFoundError

    manager = ProfileManager(tmp_path)
    manager.create("busy")
    real_rmtree = manager_module.shutil.rmtree
    seen: list[bool] = []

    def checking_rmtree(path: Path) -> None:
        # Mid-delete, the profile name is already gone: nothing can lock or recreate it.
        with pytest.raises(ProfileNotFoundError), profile_lock(manager.paths("busy").lock):
            pass
        assert manager.list() == []
        seen.append(True)
        real_rmtree(path)

    monkeypatch.setattr(manager_module.shutil, "rmtree", checking_rmtree)

    manager.remove("busy")

    assert seen == [True]
    assert list(tmp_path.joinpath("profiles").iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot rename a locked directory")
def test_waiter_does_not_recreate_a_profile_removed_meanwhile(tmp_path: Path) -> None:
    import threading
    import time

    from vk_ai.exceptions import ProfileNotFoundError

    manager = ProfileManager(tmp_path)
    manager.create("gone")
    lock_path = manager.paths("gone").lock
    errors: list[BaseException] = []

    def waiter() -> None:
        try:
            with profile_lock(lock_path):
                pass
        except BaseException as exc:
            errors.append(exc)

    with profile_lock(lock_path):
        thread = threading.Thread(target=waiter)
        thread.start()
        time.sleep(0.2)  # the waiter is queued on the in-process lock
        manager.paths("gone").directory.rename(tmp_path / "moved")
    thread.join(5)

    assert len(errors) == 1 and isinstance(errors[0], ProfileNotFoundError)
    assert not manager.paths("gone").directory.exists()
