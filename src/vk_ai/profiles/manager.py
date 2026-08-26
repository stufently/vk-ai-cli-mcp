from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from vk_ai.exceptions import InvalidProfileNameError, ProfileExistsError, ProfileNotFoundError
from vk_ai.profiles.models import Profile, utc_now

PROFILE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


@dataclass(frozen=True, slots=True)
class ProfilePaths:
    directory: Path
    metadata: Path
    cookies: Path
    lock: Path


def _secure_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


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
        )

    def create(self, slug: str, *, login_hint: str | None = None) -> Profile:
        paths = self.paths(slug)
        if paths.directory.exists():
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
            return Profile.model_validate_json(paths.metadata.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ProfileNotFoundError(f"Profile '{slug}' cannot be read.") from exc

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
        self.get(slug)
        shutil.rmtree(paths.directory)


__all__ = ["ProfileManager", "ProfilePaths", "_atomic_json_write", "_secure_directory"]
