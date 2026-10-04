from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from vk_ai.config import Settings
from vk_ai.mcp_server import build_server
from vk_ai.profiles.manager import ProfileManager


def test_build_server_uses_default_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VK_AI_DATA_DIR", str(tmp_path))

    assert build_server() is not None


def test_mcp_exposes_only_read_only_typed_tools_by_default(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner", login_hint="private@example.test")
    server = build_server(Settings(data_dir=tmp_path))

    async def inspect_server() -> tuple[list[Any], dict[str, Any] | None]:
        async with Client(server) as client:
            listed = await client.list_tools()
            result = await client.call_tool("vk_profiles_list", {})
            return listed.tools, result.structured_content

    tools, structured = asyncio.run(inspect_server())
    names = {item.name for item in tools}

    assert names == {
        "vk_profiles_list",
        "vk_auth_status",
        "vk_session_ensure",
        "vk_account_whoami",
        "vk_audio_list",
        "vk_audio_search",
        "vk_audio_get",
        "vk_audio_from_post",
        "vk_audio_popular",
        "vk_messages_list",
        "vk_messages_history",
        "vk_wall_list",
        "vk_reactions_get",
        "vk_friends_requests",
        "vk_groups_get",
    }
    # vk_session_ensure is the one default tool that mutates: it rewrites local
    # session state and touches the VK session, so it must not claim read-only.
    mutating = {"vk_session_ensure"}
    assert all(
        item.annotations is not None and item.annotations.read_only_hint
        for item in tools
        if item.name not in mutating
    )
    assert all(
        item.annotations is not None and item.annotations.read_only_hint is False
        for item in tools
        if item.name in mutating
    )
    schemas = str([item.input_schema for item in tools]).casefold()
    assert "password" not in schemas
    assert "cookie" not in schemas
    assert "token" not in schemas
    assert structured == {
        "profiles": [{"profile": "owner", "owner_id": None, "has_session": False}]
    }
    assert "private@example.test" not in str(structured)


def test_mcp_registers_confirmed_write_tools_only_when_enabled(tmp_path: Path) -> None:
    server = build_server(Settings(data_dir=tmp_path), allow_write=True)

    async def inspect_server() -> tuple[list[Any], dict[str, Any] | None]:
        async with Client(server) as client:
            listed = await client.list_tools()
            preview = await client.call_tool(
                "vk_messages_send",
                {
                    "profile": "missing",
                    "peer_id": 42,
                    "message": "hello",
                    "confirm": False,
                },
            )
            return listed.tools, preview.structured_content

    tools, preview = asyncio.run(inspect_server())
    by_name = {item.name: item for item in tools}

    assert {
        "vk_messages_send",
        "vk_wall_post",
        "vk_wall_delete",
        "vk_reactions_set",
        "vk_friends_respond",
        "vk_groups_membership_set",
    } <= by_name.keys()
    assert all(
        by_name[name].annotations.read_only_hint is False
        for name in by_name
        if name
        in {
            "vk_messages_send",
            "vk_wall_post",
            "vk_wall_delete",
            "vk_reactions_set",
            "vk_friends_respond",
            "vk_groups_membership_set",
        }
    )
    assert preview == {
        "profile": "missing",
        "action": "messages.send",
        "target": "peer:42",
        "confirmed": False,
    }


def test_mcp_tool_errors_carry_the_safe_message(tmp_path: Path) -> None:
    server = build_server(Settings(data_dir=tmp_path))

    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool("vk_auth_status", {"profile": "missing"})

    result = asyncio.run(call())

    assert result.is_error is True
    text = " ".join(getattr(item, "text", "") for item in result.content)
    assert "ProfileNotFoundError" in text
    assert "does not exist" in text
