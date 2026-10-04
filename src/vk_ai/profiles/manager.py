from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from vk_ai.constants import PROFILE_SCHEMA_VERSION
from vk_ai.exceptions import (
    InvalidProfileNameError,
    ProfileExistsError,
    ProfileLockedError,
    ProfileNotFoundError,
)
from vk_ai.identity import generate_device_identity
from vk_ai.profiles.locks import profile_lock
from vk_ai.profiles.models import Profile, utc_now

PROFILE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


@dataclass(frozen=True, slots=True)
class ProfilePaths:
    directory: Path
    metadata: Path
    cookies: Path
    lock: Path
    device_lock: Path


def _secure_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    _secure_directory(path.parent)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        temporary.replace(path)
        os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_json_write(path: Path, payload: object) -> None:
    _secure_directory(path.parent)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        temporary.replace(path)
        os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)


class ProfileManager:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.profiles_dir = data_dir / "profiles"

    @staticmethod
    def validate_slug(slug: str) -> str:
        if not PROFILE_PATTERN.fullmatch(slug) or ".." in slug:
            raise InvalidProfileNameError(
                "Profile name must be 1-64 ASCII letters, digits, dots, dashes or underscores; "
                "'..' is not allowed."
            )
        return slug

    def paths(self, slug: str) -> ProfilePaths:
        valid_slug = self.validate_slug(slug)
        directory = self.profiles_dir / valid_slug
        return ProfilePaths(
            directory=directory,
            metadata=directory / "profile.json",
            cookies=directory / "cookies.json",
            lock=directory / "profile.lock",
            device_lock=directory / "device.lock",
        )

    def create(self, slug: str, *, login_hint: str | None = None) -> Profile:
        paths = self.paths(slug)
        if paths.metadata.exists():
            raise ProfileExistsError(f"Profile '{slug}' already exists.")
        _secure_directory(self.data_dir)
        _secure_directory(self.profiles_dir)
        _secure_directory(paths.directory)
        profile = Profile(slug=slug, login_hint=login_hint)
        _atomic_json_write(paths.metadata, profile.model_dump(mode="json"))
        return profile

    def get(self, slug: str) -> Profile:
        paths = self.paths(slug)
        if not paths.metadata.is_file():
            raise ProfileNotFoundError(f"Profile '{slug}' does not exist.")
        try:
            payload = json.loads(paths.metadata.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ProfileNotFoundError(f"Profile '{slug}' cannot be read.") from exc
        if not isinstance(payload, dict):
            raise ProfileNotFoundError(f"Profile '{slug}' cannot be read.")
        version = payload.get("schema_version")
        if isinstance(version, int) and version > PROFILE_SCHEMA_VERSION:
            # Rewriting it as an older schema would silently drop what a newer release stored.
            raise ProfileNotFoundError(
                f"Profile '{slug}' was written by a newer vk-ai version; upgrade to use it."
            )
        try:
            profile = Profile.model_validate(self._migrated(payload))
        except ValueError as exc:
            raise ProfileNotFoundError(f"Profile '{slug}' cannot be read.") from exc
        if payload.get("schema_version") != PROFILE_SCHEMA_VERSION or "device" not in payload:
            profile = self._persist_migration(paths, profile)
        return profile

    def _persist_migration(self, paths: ProfilePaths, profile: Profile) -> Profile:
        """Store the freshly minted identity, letting one writer win if several race.

        A dedicated lock file is used because callers already hold ``profile.lock``
        around ``get()``, and the underlying file lock is not reentrant.
        """
        try:
            with profile_lock(paths.device_lock, timeout=5):
                current = json.loads(paths.metadata.read_text(encoding="utf-8"))
                if isinstance(current, dict) and "device" in current:
                    return Profile.model_validate(self._migrated(current))
                _atomic_json_write(paths.metadata, profile.model_dump(mode="json"))
                return profile
        except (ProfileLockedError, OSError, ValueError):
            # Losing the race is not fatal: the identity on disk still wins next read.
            return profile

    @staticmethod
    def _migrated(payload: dict[str, object]) -> dict[str, object]:
        """Carry a pre-device profile forward without disturbing its stored fields."""
        upgraded = dict(payload)
        upgraded.setdefault("device", generate_device_identity().model_dump(mode="json"))
        upgraded["schema_version"] = PROFILE_SCHEMA_VERSION
        return upgraded

    def save(self, profile: Profile) -> None:
        self.get(profile.slug)
        updated = profile.model_copy(update={"updated_at": utc_now()})
        _atomic_json_write(self.paths(profile.slug).metadata, updated.model_dump(mode="json"))

    def list(self) -> list[Profile]:
        if not self.profiles_dir.is_dir():
            return []
        profiles: list[Profile] = []
        for child in sorted(self.profiles_dir.iterdir()):
            if child.is_dir():
                try:
                    profiles.append(self.get(child.name))
                except (InvalidProfileNameError, ProfileNotFoundError):
                    continue
        return profiles

    def remove(self, slug: str) -> None:
        paths = self.paths(slug)
        if not paths.directory.is_dir():
            raise ProfileNotFoundError(f"Profile '{slug}' does not exist.")
        # Unreadable metadata must not make a profile impossible to delete. The directory
        # is renamed away first, atomically: once gone, profile_lock refuses the name, so
        # no other process can recreate profile.lock while the tree is being removed.
        tombstone = self.profiles_dir / f".{slug}.removing-{uuid.uuid4().hex}"
        if os.name == "nt":
            # Windows cannot rename a directory holding an open lock file: probe only.
            with profile_lock(paths.lock):
                pass
            paths.directory.rename(tombstone)
        else:
            with profile_lock(paths.lock):
                paths.directory.rename(tombstone)
        shutil.rmtree(tombstone)


__all__ = [
    "ProfileManager",
    "ProfilePaths",
    "_atomic_json_write",
    "_atomic_write_bytes",
    "_secure_directory",
]
