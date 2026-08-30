from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from vk_ai.constants import PROFILE_SCHEMA_VERSION
from vk_ai.identity import DeviceIdentity, generate_device_identity


def utc_now() -> datetime:
    return datetime.now(UTC)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = PROFILE_SCHEMA_VERSION
    slug: str
    login_hint: str | None = None
    owner_id: int | None = None
    device: DeviceIdentity = Field(default_factory=generate_device_identity)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
