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


def test_mcp_exposes_only_read_only_typed_tools(tmp_path: Path) -> None:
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
        "vk_account_whoami",
        "vk_audio_list",
        "vk_audio_search",
        "vk_audio_get",
        "vk_audio_from_post",
        "vk_audio_popular",
    }
    assert all(item.annotations is not None and item.annotations.read_only_hint for item in tools)
    schemas = str([item.input_schema for item in tools]).casefold()
    assert "password" not in schemas
    assert "cookie" not in schemas
    assert "token" not in schemas
    assert structured == {
        "profiles": [{"profile": "owner", "owner_id": None, "has_session": False}]
    }
    assert "private@example.test" not in str(structured)
