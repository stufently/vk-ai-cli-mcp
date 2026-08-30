from __future__ import annotations

import secrets
import string
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

# Pinned deliberately: the bare "chrome" alias moves with every curl_cffi release and
# would change the TLS fingerprint of an already established VK session.
PINNED_IMPERSONATE: Final = "chrome150"
PINNED_USER_AGENT: Final = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
)
ACCEPT_LANGUAGE: Final = "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
# VK's mobile web reads this cookie to decide the layout; it doubles as a device trait.
SCREEN_TRAIT: Final = "1920/1080/2/!!-!!!!"
DEVICE_NAME: Final = "Chrome, macOS"

DEVICE_ID_ALPHABET: Final = f"{string.digits}{string.ascii_letters}-_"
DEVICE_ID_LENGTH: Final = 21
UUID_ALPHABET: Final = "qazwsxedcrfvtgbyhnujmikol"
UUID_LENGTH: Final = 6

NonBlank = Annotated[str, StringConstraints(min_length=1, max_length=256, strip_whitespace=False)]


class DeviceIdentity(BaseModel):
    """The stable device traits VK sees; generated once per profile and never rotated."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    device_id: NonBlank
    uuid: NonBlank
    device_name: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    impersonate: NonBlank = PINNED_IMPERSONATE
    user_agent: NonBlank = PINNED_USER_AGENT
    accept_language: NonBlank = ACCEPT_LANGUAGE
    screen: NonBlank = SCREEN_TRAIT

    @field_validator("*")
    @classmethod
    def _reject_control_characters(cls, value: str) -> str:
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("Device identity values must not contain control characters.")
        return value


def generate_device_identity() -> DeviceIdentity:
    """Mint the one device identity a profile keeps for its whole lifetime."""
    return DeviceIdentity(
        device_id="".join(secrets.choice(DEVICE_ID_ALPHABET) for _ in range(DEVICE_ID_LENGTH)),
        uuid="".join(secrets.choice(UUID_ALPHABET) for _ in range(UUID_LENGTH)),
        device_name=DEVICE_NAME,
    )


__all__ = [
    "ACCEPT_LANGUAGE",
    "PINNED_IMPERSONATE",
    "PINNED_USER_AGENT",
    "SCREEN_TRAIT",
    "DeviceIdentity",
    "generate_device_identity",
]
