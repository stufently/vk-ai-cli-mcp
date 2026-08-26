from __future__ import annotations

from typing import Any

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from vk_ai.account import AccountService
from vk_ai.audio import CookieAudioService
from vk_ai.auth import CookieAuthManager
from vk_ai.config import Settings
from vk_ai.profiles import ProfileManager
from vk_ai.version import __version__

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)


def build_server(settings: Settings | None = None) -> MCPServer:
    resolved = settings or Settings.from_environment()
    profiles = ProfileManager(resolved.data_dir)
    auth = CookieAuthManager(profiles)
    account = AccountService(profiles)
    audio = CookieAudioService(profiles)
    server = MCPServer(
        "vk-ai-cli-mcp",
        version=__version__,
        instructions=(
            "Read-only access to VK profiles authenticated locally with `vk-ai auth login`. "
            "This server never accepts passwords, cookies, tokens, or arbitrary VK endpoints."
        ),
    )

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_profiles_list() -> dict[str, list[dict[str, Any]]]:
        """List local VK profile names without login hints or cookie values."""
        return {
            "profiles": [
                {
                    "profile": item.slug,
                    "owner_id": item.owner_id,
                    "has_session": profiles.paths(item.slug).cookies.is_file(),
                }
                for item in profiles.list()
            ]
        }

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_auth_status(profile: str) -> dict[str, Any]:
        """Check whether a local profile's saved VK web session is authenticated."""
        return auth.status(profile).model_dump(mode="json")

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_account_whoami(profile: str) -> dict[str, Any]:
        """Return the VK user ID represented by a saved web session."""
        return account.whoami(profile).model_dump(mode="json")

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_audio_list(
        profile: str,
        owner_id: int | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, list[dict[str, Any]]]:
        """List audio metadata visible to the account; stream URLs are omitted."""
        tracks = audio.list_tracks(
            profile,
            owner_id=owner_id,
            limit=limit,
            offset=offset,
            include_url=False,
        )
        return {"tracks": [item.model_dump(mode="json", exclude_none=True) for item in tracks]}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_audio_search(
        profile: str,
        query: str,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, list[dict[str, Any]]]:
        """Search VK audio metadata through the authenticated web session."""
        tracks = audio.search(
            profile,
            query,
            limit=limit,
            offset=offset,
            include_url=False,
        )
        return {"tracks": [item.model_dump(mode="json", exclude_none=True) for item in tracks]}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_audio_get(profile: str, owner_id: int, audio_id: int) -> dict[str, Any]:
        """Get one VK audio track by owner and track ID; stream URL is omitted."""
        track = audio.get_track(
            profile,
            owner_id,
            audio_id,
            include_url=False,
        )
        return track.model_dump(mode="json", exclude_none=True)

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_audio_from_post(
        profile: str,
        owner_id: int,
        post_id: int,
        limit: int = 20,
    ) -> dict[str, list[dict[str, Any]]]:
        """List audio metadata attached to a specific VK post."""
        tracks = audio.from_post(
            profile,
            owner_id,
            post_id,
            limit=limit,
            include_url=False,
        )
        return {"tracks": [item.model_dump(mode="json", exclude_none=True) for item in tracks]}

    @server.tool(annotations=READ_ONLY, structured_output=True)
    def vk_audio_popular(
        profile: str,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, list[dict[str, Any]]]:
        """List popular VK audio metadata visible to the authenticated account."""
        tracks = audio.popular(
            profile,
            limit=limit,
            offset=offset,
            include_url=False,
        )
        return {"tracks": [item.model_dump(mode="json", exclude_none=True) for item in tracks]}

    return server
