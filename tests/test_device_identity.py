from __future__ import annotations

import re

import pytest

from vk_ai.identity import (
    ACCEPT_LANGUAGE,
    PINNED_IMPERSONATE,
    PINNED_USER_AGENT,
    DeviceIdentity,
    generate_device_identity,
)

DEVICE_ID_PATTERN = re.compile(r"[0-9A-Za-z_-]{21}\Z")
UUID_PATTERN = re.compile(r"[a-z]{6}\Z")


def test_generated_identity_matches_vk_expected_shapes() -> None:
    identity = generate_device_identity()

    assert DEVICE_ID_PATTERN.fullmatch(identity.device_id)
    assert UUID_PATTERN.fullmatch(identity.uuid)
    assert identity.impersonate == PINNED_IMPERSONATE
    assert identity.user_agent == PINNED_USER_AGENT
    assert identity.accept_language == ACCEPT_LANGUAGE


def test_generated_device_name_is_not_the_tool_name() -> None:
    identity = generate_device_identity()

    assert "vk-ai" not in identity.device_name.casefold()
    assert identity.device_name.strip() == identity.device_name
    assert 0 < len(identity.device_name) <= 64


def test_each_generated_identity_is_distinct() -> None:
    first = generate_device_identity()
    second = generate_device_identity()

    assert first.device_id != second.device_id
    assert first.uuid != second.uuid


def test_identity_round_trips_through_serialisation() -> None:
    identity = generate_device_identity()

    restored = DeviceIdentity.model_validate(identity.model_dump(mode="json"))

    assert restored == identity


def test_pinned_impersonate_is_an_exact_version_not_a_moving_alias() -> None:
    # A bare "chrome" alias silently changes the TLS fingerprint on dependency upgrades.
    assert PINNED_IMPERSONATE != "chrome"
    assert re.fullmatch(r"chrome\d+", PINNED_IMPERSONATE)


def test_pinned_user_agent_reports_the_pinned_chrome_major() -> None:
    major = PINNED_IMPERSONATE.removeprefix("chrome")

    assert f"Chrome/{major}." in PINNED_USER_AGENT


def test_pinned_impersonate_is_supported_by_the_installed_transport() -> None:
    import typing

    from curl_cffi.requests.impersonate import BrowserTypeLiteral

    assert PINNED_IMPERSONATE in typing.get_args(BrowserTypeLiteral)


@pytest.mark.parametrize("field", ["device_id", "uuid", "device_name", "user_agent"])
def test_identity_rejects_blank_required_fields(field: str) -> None:
    payload = generate_device_identity().model_dump(mode="json")
    payload[field] = ""

    with pytest.raises(ValueError):
        DeviceIdentity.model_validate(payload)


def test_identity_rejects_control_characters_in_device_name() -> None:
    payload = generate_device_identity().model_dump(mode="json")
    payload["device_name"] = "Chrome\nLinux"

    with pytest.raises(ValueError):
        DeviceIdentity.model_validate(payload)
