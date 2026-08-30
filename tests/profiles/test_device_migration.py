from __future__ import annotations

import json
from pathlib import Path

from vk_ai.constants import PROFILE_SCHEMA_VERSION
from vk_ai.profiles.manager import ProfileManager


def write_legacy_profile(manager: ProfileManager, slug: str) -> Path:
    paths = manager.paths(slug)
    paths.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths.metadata.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "slug": slug,
                "login_hint": None,
                "owner_id": 42,
                "created_at": "2026-08-28T05:16:13.115623Z",
                "updated_at": "2026-08-28T05:16:13.115627Z",
            }
        ),
        encoding="utf-8",
    )
    return paths.metadata


def test_new_profile_gets_a_device_identity(tmp_path: Path) -> None:
    manager = ProfileManager(tmp_path)

    profile = manager.create("personal")

    assert profile.device is not None
    assert profile.schema_version == PROFILE_SCHEMA_VERSION


def test_legacy_profile_is_migrated_without_losing_data(tmp_path: Path) -> None:
    manager = ProfileManager(tmp_path)
    write_legacy_profile(manager, "legacy")

    profile = manager.get("legacy")

    assert profile.owner_id == 42
    assert profile.device is not None
    assert profile.schema_version == PROFILE_SCHEMA_VERSION


def test_migrated_identity_is_persisted_and_stable_across_reads(tmp_path: Path) -> None:
    manager = ProfileManager(tmp_path)
    write_legacy_profile(manager, "legacy")

    first = manager.get("legacy")
    second = manager.get("legacy")
    stored = json.loads(manager.paths("legacy").metadata.read_text(encoding="utf-8"))

    assert first.device == second.device
    assert stored["schema_version"] == PROFILE_SCHEMA_VERSION
    assert stored["device"]["device_id"] == first.device.device_id


def test_identity_survives_an_unrelated_profile_update(tmp_path: Path) -> None:
    manager = ProfileManager(tmp_path)
    manager.create("personal")
    original = manager.get("personal").device

    manager.save(manager.get("personal").model_copy(update={"owner_id": 7}))

    assert manager.get("personal").device == original
    assert manager.get("personal").owner_id == 7


def test_each_profile_gets_its_own_identity(tmp_path: Path) -> None:
    manager = ProfileManager(tmp_path)

    first = manager.create("one")
    second = manager.create("two")

    assert first.device.device_id != second.device.device_id


def test_migration_does_not_deadlock_under_the_caller_profile_lock(tmp_path: Path) -> None:
    # login_qr and friends already hold profile.lock while calling get().
    from vk_ai.profiles.locks import profile_lock

    manager = ProfileManager(tmp_path)
    write_legacy_profile(manager, "legacy")

    with profile_lock(manager.paths("legacy").lock):
        profile = manager.get("legacy")

    assert profile.device is not None


def test_concurrent_first_reads_agree_on_one_identity(tmp_path: Path) -> None:
    import concurrent.futures

    manager = ProfileManager(tmp_path)
    write_legacy_profile(manager, "legacy")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        identities = [
            f.result().device.device_id
            for f in [pool.submit(manager.get, "legacy") for _ in range(8)]
        ]

    assert len(set(identities)) == 1
