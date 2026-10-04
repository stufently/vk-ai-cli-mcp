from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from vk_ai.account import AccountService
from vk_ai.audio import CookieAudioService
from vk_ai.auth import CookieAuthManager
from vk_ai.config import Settings
from vk_ai.exceptions import (
    ChallengeRequiredError,
    ProfileLockedError,
    ReauthRequiredError,
    SessionUnavailableError,
    VKAIError,
)
from vk_ai.profiles import ProfileManager
from vk_ai.social import SocialService
from vk_ai.version import __version__

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

# Not read-only: it rewrites local session state and touches the VK session itself.
MAINTENANCE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)


type ToolFn = Callable[..., Any]


def _safe_errors[F: ToolFn](fn: F) -> F:
    """Surface a VKAIError's message to the model; the SDK hides any other exception text.

    VKAIError messages are written to be shown (no secrets, no paths), and the model
    needs them: "outcome unknown" means do not blindly retry a write.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except VKAIError as exc:
            raise ToolError(f"{type(exc).__name__}: {exc}") from exc

    return wrapper  # type: ignore[return-value]


def build_server(settings: Settings | None = None, *, allow_write: bool = False) -> MCPServer:
    resolved = settings or Settings.from_environment()
    profiles = ProfileManager(resolved.data_dir)
    auth = CookieAuthManager(profiles)
    account = AccountService(profiles)
    audio = CookieAudioService(profiles)
    social = SocialService(profiles)
    server = MCPServer(
        "vk-ai-cli-mcp",
        version=__version__,
        instructions=(
            "Typed access to VK profiles authenticated locally with `vk-ai auth login`. "
            "Write tools require server-side --allow-write and per-call confirm=true. "
            "This server never accepts passwords, cookies, tokens, or arbitrary VK endpoints."
        ),
    )

    def tool(**options: Any) -> Callable[[ToolFn], ToolFn]:
        register = server.tool(**options)

        def decorator(fn: ToolFn) -> ToolFn:
            register(_safe_errors(fn))
            return fn

        return decorator

    @tool(annotations=READ_ONLY, structured_output=True)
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

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_auth_status(profile: str) -> dict[str, Any]:
        """Check whether a local profile's saved VK web session is authenticated."""
        return auth.status(profile).model_dump(mode="json")

    @tool(annotations=MAINTENANCE, structured_output=True)
    def vk_session_ensure(profile: str) -> dict[str, Any]:
        """Renew the profile's VK session silently and report what it still needs.

        Never raises for an expired session: the caller gets a stage it can act on.
        """
        try:
            outcome = auth.ensure(profile)
        except ChallengeRequiredError as exc:
            return {
                "profile": profile,
                "stage": "challenge_required",
                "challenge_url": exc.url,
                "detail": (
                    "VK asked the account owner to confirm this device. Open the link, "
                    "confirm, then call this tool again."
                ),
            }
        except ReauthRequiredError as exc:
            return {
                "profile": profile,
                "stage": "login_required",
                "challenge_url": None,
                "detail": f"{exc} Run `vk-ai auth login <profile> --method qr` once.",
            }
        except (SessionUnavailableError, ProfileLockedError) as exc:
            return {
                "profile": profile,
                "stage": "unavailable",
                "challenge_url": None,
                "detail": f"{exc} This is temporary; retry rather than logging in again.",
            }
        detail = "The VK session is usable."
        if outcome.proxy_changed:
            detail += (
                " Note: this session was created behind a different proxy or IP;"
                " VK may ask for a verification."
            )
        return {
            "profile": profile,
            "stage": outcome.stage.value,
            "challenge_url": None,
            "detail": detail,
        }

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_account_whoami(profile: str) -> dict[str, Any]:
        """Return the VK user ID represented by a saved web session."""
        return account.whoami(profile).model_dump(mode="json")

    @tool(annotations=READ_ONLY, structured_output=True)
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

    @tool(annotations=READ_ONLY, structured_output=True)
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

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_audio_get(profile: str, owner_id: int, audio_id: int) -> dict[str, Any]:
        """Get one VK audio track by owner and track ID; stream URL is omitted."""
        track = audio.get_track(
            profile,
            owner_id,
            audio_id,
            include_url=False,
        )
        return track.model_dump(mode="json", exclude_none=True)

    @tool(annotations=READ_ONLY, structured_output=True)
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

    @tool(annotations=READ_ONLY, structured_output=True)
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

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_messages_list(profile: str, limit: int = 20) -> dict[str, list[dict[str, Any]]]:
        """List conversations visible to the authenticated web account."""
        items = social.conversations(profile, limit=limit)
        return {"conversations": [item.model_dump(mode="json") for item in items]}

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_messages_history(
        profile: str,
        peer_id: int,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Read recent text from one explicit conversation."""
        return social.message_history(profile, peer_id, limit=limit).model_dump(mode="json")

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_wall_list(
        profile: str,
        owner_id: int | None = None,
        limit: int = 20,
    ) -> dict[str, list[dict[str, Any]]]:
        """List visible posts from one VK wall."""
        items = social.wall_posts(profile, owner_id=owner_id, limit=limit)
        return {"posts": [item.model_dump(mode="json") for item in items]}

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_reactions_get(profile: str, owner_id: int, post_id: int) -> dict[str, Any]:
        """Read the account's like state for one explicit wall post."""
        return social.reaction_state(profile, owner_id, post_id).model_dump(mode="json")

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_friends_requests(profile: str, limit: int = 20) -> dict[str, list[dict[str, Any]]]:
        """List incoming friend requests."""
        items = social.friend_requests(profile, limit=limit)
        return {"requests": [item.model_dump(mode="json") for item in items]}

    @tool(annotations=READ_ONLY, structured_output=True)
    def vk_groups_get(profile: str, group: str) -> dict[str, Any]:
        """Read a group's title and membership state."""
        return social.group_summary(profile, group).model_dump(mode="json")

    if allow_write:

        @tool(annotations=WRITE, structured_output=True)
        def vk_messages_send(
            profile: str,
            peer_id: int,
            message: str,
            confirm: bool = False,
        ) -> dict[str, Any]:
            """Preview or send one text message to one explicit peer."""
            return social.send_message(profile, peer_id, message, confirm=confirm).model_dump(
                mode="json"
            )

        @tool(annotations=WRITE, structured_output=True)
        def vk_wall_post(
            profile: str,
            message: str,
            confirm: bool = False,
        ) -> dict[str, Any]:
            """Preview or create one text post on the authenticated account's wall."""
            return social.wall_post(profile, message, confirm=confirm).model_dump(mode="json")

        @tool(annotations=WRITE, structured_output=True)
        def vk_wall_delete(
            profile: str,
            owner_id: int,
            post_id: int,
            confirm: bool = False,
        ) -> dict[str, Any]:
            """Preview or delete one explicit post from the authenticated account's wall."""
            return social.wall_delete(profile, owner_id, post_id, confirm=confirm).model_dump(
                mode="json"
            )

        @tool(annotations=WRITE, structured_output=True)
        def vk_reactions_set(
            profile: str,
            owner_id: int,
            post_id: int,
            liked: bool,
            confirm: bool = False,
        ) -> dict[str, Any]:
            """Preview or set the account's like state for one explicit wall post."""
            return social.set_reaction(
                profile, owner_id, post_id, liked, confirm=confirm
            ).model_dump(mode="json")

        @tool(annotations=WRITE, structured_output=True)
        def vk_friends_respond(
            profile: str,
            user_id: int,
            accept: bool,
            confirm: bool = False,
        ) -> dict[str, Any]:
            """Preview or accept/decline one explicit incoming friend request."""
            return social.respond_friend(profile, user_id, accept, confirm=confirm).model_dump(
                mode="json"
            )

        @tool(annotations=WRITE, structured_output=True)
        def vk_groups_membership_set(
            profile: str,
            group: str,
            joined: bool,
            confirm: bool = False,
        ) -> dict[str, Any]:
            """Preview or join/leave one explicit group."""
            return social.set_group_membership(profile, group, joined, confirm=confirm).model_dump(
                mode="json"
            )

    return server
