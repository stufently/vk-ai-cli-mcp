from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from mcp import Client

from vk_ai.auth.lifecycle import SESSION_STATE_FILENAME
from vk_ai.auth.session_state import SessionState, SessionStateStore
from vk_ai.config import Settings
from vk_ai.mcp_server import build_server
from vk_ai.profiles.manager import ProfileManager

CHALLENGE_URL = "https://id.vk.ru/not_robot_captcha?token=abc"


def call(server: Any, tool: str, arguments: dict[str, Any]) -> Any:
    async def run() -> Any:
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    return asyncio.run(run())


def profile_with_session(tmp_path: Path) -> ProfileManager:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    profiles.paths("owner").cookies.write_text(
        '{"schema_version": 1, "cookies": []}', encoding="utf-8"
    )
    return profiles


def test_session_tool_is_exposed(tmp_path: Path) -> None:
    server = build_server(Settings(data_dir=tmp_path))

    async def run() -> set[str]:
        async with Client(server) as client:
            return {item.name for item in (await client.list_tools()).tools}

    assert "vk_session_ensure" in asyncio.run(run())


def test_session_ensure_reports_a_pending_challenge_instead_of_failing(tmp_path: Path) -> None:
    profiles = profile_with_session(tmp_path)
    store = SessionStateStore(profiles.paths("owner").directory / SESSION_STATE_FILENAME)
    store.save(SessionState().with_challenge(CHALLENGE_URL))
    server = build_server(Settings(data_dir=tmp_path))

    result = call(server, "vk_session_ensure", {"profile": "owner"})

    assert result.structured_content is not None
    assert result.structured_content["stage"] == "challenge_required"
    assert result.structured_content["challenge_url"] == CHALLENGE_URL


def test_session_ensure_reports_when_a_new_qr_login_is_needed(tmp_path: Path) -> None:
    profiles = ProfileManager(tmp_path)
    profiles.create("owner")
    server = build_server(Settings(data_dir=tmp_path))

    result = call(server, "vk_session_ensure", {"profile": "owner"})

    assert result.structured_content is not None
    assert result.structured_content["stage"] == "login_required"
    assert result.structured_content["challenge_url"] is None


def test_session_ensure_never_leaks_the_stored_token(tmp_path: Path) -> None:
    profiles = profile_with_session(tmp_path)
    store = SessionStateStore(profiles.paths("owner").directory / SESSION_STATE_FILENAME)
    store.save(SessionState(access_token="super-secret-token").with_challenge(CHALLENGE_URL))
    server = build_server(Settings(data_dir=tmp_path))

    result = call(server, "vk_session_ensure", {"profile": "owner"})

    assert "super-secret-token" not in str(result.structured_content)


def test_session_ensure_is_not_annotated_read_only(tmp_path: Path) -> None:
    # It rewrites session.json, sometimes cookies.json, and touches the VK session.
    server = build_server(Settings(data_dir=tmp_path))

    async def run() -> Any:
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            return next(item for item in tools if item.name == "vk_session_ensure")

    tool = asyncio.run(run())

    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is False


def test_session_ensure_reports_a_transient_failure_separately(tmp_path: Path) -> None:
    import vk_ai.mcp_server.server as server_module

    profiles = profile_with_session(tmp_path)
    assert profiles is not None
    server = build_server(Settings(data_dir=tmp_path))

    def unavailable(*_args: Any, **_kwargs: Any) -> Any:
        raise server_module.SessionUnavailableError("VK is unreachable right now.")

    original = server_module.CookieAuthManager.ensure
    server_module.CookieAuthManager.ensure = unavailable  # type: ignore[method-assign]
    try:
        result = call(server, "vk_session_ensure", {"profile": "owner"})
    finally:
        server_module.CookieAuthManager.ensure = original  # type: ignore[method-assign]

    assert result.structured_content is not None
    assert result.structured_content["stage"] == "unavailable"
