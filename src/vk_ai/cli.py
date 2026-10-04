from __future__ import annotations

import io
import json
import os
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Annotated, cast

import qrcode  # type: ignore[import-untyped]
import typer
from pydantic import BaseModel, SecretStr
from rich.console import Console
from rich.table import Table
from typer._click import ClickException as TyperClickException

from vk_ai.account import AccountService
from vk_ai.audio import AudioAlbum, AudioTrack, CookieAudioService
from vk_ai.auth import AuthState, AuthStatus, CookieAuthManager
from vk_ai.auth.lifecycle import SessionOutcome
from vk_ai.config import Settings, load_local_environment
from vk_ai.diagnostics import build_doctor_report
from vk_ai.exceptions import (
    AuthenticationError,
    ChallengeRequiredError,
    HumanActionRequiredError,
    ProfileLockedError,
    ReauthRequiredError,
    SessionUnavailableError,
    VKAIError,
)
from vk_ai.profiles import ProfileManager
from vk_ai.social import SocialService
from vk_ai.version import __version__

app = typer.Typer(help="Manage cookie-first VK account automation profiles.", no_args_is_help=True)
profile_app = typer.Typer(help="Create and manage local profiles.")
auth_app = typer.Typer(help="Log in to VK web sessions without a VK Developers app.")
session_app = typer.Typer(help="Keep saved VK sessions usable without manual steps.")
account_app = typer.Typer(help="Inspect the authenticated VK account.")
audio_app = typer.Typer(help="Read VK audio through the web session.")
mcp_app = typer.Typer(help="Run the MCP server.")
messages_app = typer.Typer(help="Read and send VK messages.")
wall_app = typer.Typer(help="Create and delete posts on the account's wall.")
reactions_app = typer.Typer(help="Set reactions on explicit VK objects.")
friends_app = typer.Typer(help="Read and respond to incoming friend requests.")
groups_app = typer.Typer(help="Read and change VK group membership.")
app.add_typer(profile_app, name="profile")
app.add_typer(auth_app, name="auth")
app.add_typer(session_app, name="session")
app.add_typer(account_app, name="account")
app.add_typer(audio_app, name="audio")
app.add_typer(mcp_app, name="mcp")
app.add_typer(messages_app, name="messages")
app.add_typer(wall_app, name="wall")
app.add_typer(reactions_app, name="reactions")
app.add_typer(friends_app, name="friends")
app.add_typer(groups_app, name="groups")
console = Console()
error_console = Console(stderr=True)

# Distinct codes so an unattended run can branch on the outcome.
# Kept clear of 1 (any error) and 2 (click usage errors): a cron wrapper must not read a
# mistyped command as "go confirm the verification on your phone".
CHALLENGE_EXIT_CODE = 10
REAUTH_EXIT_CODE = 11
UNAVAILABLE_EXIT_CODE = 12


class AuthMethod(StrEnum):
    AUTO = "auto"
    PASSWORD = "password"
    QR = "qr"


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


def _profiles() -> ProfileManager:
    return ProfileManager(Settings.from_environment().data_dir)


def _auth() -> CookieAuthManager:
    return CookieAuthManager(_profiles())


def _audio() -> CookieAudioService:
    return CookieAudioService(_profiles())


def _social() -> SocialService:
    return SocialService(_profiles())


def _emit_model(value: object) -> None:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    typer.echo(json.dumps(value, ensure_ascii=False))


def _confirmed(yes: bool, prompt: str) -> bool:
    # Declining is an abort, not a successful preview: scripts must not read it as done.
    return yes or typer.confirm(prompt, abort=True)


def _print_status(status: AuthStatus, *, json_output: bool) -> None:
    if json_output:
        typer.echo(json.dumps(status.model_dump(mode="json"), ensure_ascii=False))
        return
    console.print(f"[bold]{status.profile}[/bold]: {status.state.value}")
    if status.detail:
        console.print(status.detail)


@app.callback()
def root(
    version_flag: Annotated[
        bool,
        typer.Option(
            "--version",
            is_eager=True,
            callback=_version_callback,
            help="Show the installed version and exit.",
        ),
    ] = False,
) -> None:
    del version_flag


@profile_app.command("create")
def profile_create(
    name: Annotated[str, typer.Argument(help="Local profile name.")],
    login: Annotated[
        str | None,
        typer.Option(
            "--login", help="Optional phone/email hint; passwords are never accepted here."
        ),
    ] = None,
) -> None:
    profile = _profiles().create(name, login_hint=login)
    console.print(f"Created profile [bold]{profile.slug}[/bold].")


@profile_app.command("list")
def profile_list(
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit machine-readable JSON.")
    ] = False,
) -> None:
    profiles = _profiles().list()
    if json_output:
        typer.echo(
            json.dumps([item.model_dump(mode="json") for item in profiles], ensure_ascii=False)
        )
        return
    table = Table("Profile", "Login hint", "Updated")
    for item in profiles:
        table.add_row(item.slug, item.login_hint or "—", item.updated_at.isoformat())
    console.print(table)


@profile_app.command("show")
def profile_show(
    name: Annotated[str, typer.Argument(help="Local profile name.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    profile = _profiles().get(name)
    if json_output:
        typer.echo(json.dumps(profile.model_dump(mode="json"), ensure_ascii=False))
    else:
        console.print(f"[bold]Profile:[/bold] {profile.slug}")
        console.print(f"[bold]Login hint:[/bold] {profile.login_hint or 'not set'}")
        console.print(f"[bold]Owner ID:[/bold] {profile.owner_id or 'not resolved'}")
        console.print(f"[bold]Updated:[/bold] {profile.updated_at.isoformat()}")


@profile_app.command("remove")
def profile_remove(
    name: Annotated[str, typer.Argument(help="Local profile name.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip confirmation.")] = False,
) -> None:
    if not yes and not typer.confirm(f"Delete local profile '{name}' and its cookies?"):
        raise typer.Abort()
    _profiles().remove(name)
    console.print(f"Removed local profile [bold]{name}[/bold].")


@auth_app.command("login")
def auth_login(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    login: Annotated[
        str | None,
        typer.Option("--login", help="VK phone or email; prompted when omitted."),
    ] = None,
    accept_risk: Annotated[
        bool,
        typer.Option("--accept-risk", help="Acknowledge unofficial web automation risk."),
    ] = False,
    method: Annotated[
        AuthMethod,
        typer.Option("--method", help="Authentication strategy: auto, password or qr."),
    ] = AuthMethod.AUTO,
) -> None:
    metadata = _profiles().get(profile)
    if not accept_risk:
        console.print(
            "[yellow]This uses VK's unofficial web login. "
            "VK can change it or restrict the account.[/yellow]"
        )
        if not typer.confirm("Continue?"):
            raise typer.Abort()

    manager = _auth()
    if method in {AuthMethod.AUTO, AuthMethod.QR}:
        saved_status = manager.status(profile)
        if saved_status.state is AuthState.AUTHENTICATED:
            _print_status(saved_status, json_output=False)
            return

    if method is AuthMethod.QR:
        _run_qr_login(manager, profile)
        return

    login_value = login or metadata.login_hint or typer.prompt("VK phone or email")
    password = SecretStr(typer.prompt("VK password", hide_input=True))

    def otp_provider() -> str:
        return cast(str, typer.prompt("VK verification code"))

    def captcha_provider(url: str, image: bytes | None, challenge_url: str | None) -> str:
        if challenge_url:
            console.print(f"Complete this VK challenge: {challenge_url}")
            return cast(
                str,
                typer.prompt("Paste the final redirect URL or captcha success token"),
            )
        console.print(f"Open this VK captcha: {url}")
        image_path: Path | None = None
        if image:
            with tempfile.NamedTemporaryFile(
                prefix="vk-ai-captcha-",
                suffix=".jpg",
                delete=False,
            ) as captcha_file:
                captcha_file.write(image)
                image_path = Path(captcha_file.name)
            console.print(f"Or open the downloaded image: {image_path}")
        try:
            return cast(str, typer.prompt("Captcha answer"))
        finally:
            if image_path is not None:
                image_path.unlink(missing_ok=True)

    try:
        status = manager.login(profile, login_value, password, otp_provider, captcha_provider)
    except HumanActionRequiredError as exc:
        # Retrying right after an anti-bot check is what the check is watching for.
        console.print(f"[yellow]VK asked for a verification: {exc}[/yellow]")
        if exc.url:
            console.print(exc.url, markup=False, highlight=False)
        console.print("Confirm it, then run this command again. Not retrying automatically.")
        raise typer.Exit(code=CHALLENGE_EXIT_CODE) from exc
    except AuthenticationError as exc:
        if method is AuthMethod.PASSWORD:
            raise
        console.print(f"[yellow]Password login unavailable: {exc}[/yellow]")
        console.print("Falling back to QR approval without another password attempt.")
        _run_qr_login(manager, profile)
        return
    _print_status(status, json_output=False)


def _run_qr_login(manager: CookieAuthManager, profile: str) -> None:
    def challenge_handler(url: str, remaining_seconds: int) -> None:
        console.print(
            f"Approve this login in the VK mobile app within {remaining_seconds} seconds:"
        )
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        output = io.StringIO()
        qr.print_ascii(out=output, invert=True)
        console.print(output.getvalue(), markup=False, highlight=False, end="")
        console.print(url, markup=False, highlight=False)
        console.print("Waiting for VK approval…")

    def otp_provider() -> str:
        return cast(str, typer.prompt("VK QR confirmation code"))

    status = manager.login_qr(profile, challenge_handler, otp_provider)
    _print_status(status, json_output=False)


@session_app.command("ensure")
def session_ensure(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Renew the saved session if needed and report whether it is usable.

    Exit codes let an unattended run branch: 0 usable, 10 verification pending,
    11 a fresh QR login is required, 12 VK was unreachable or the profile was busy and a
    later retry is right, 1 any other error.
    """
    try:
        outcome: SessionOutcome = _auth().ensure(profile)
    except ChallengeRequiredError as exc:
        _print_session_result(
            profile, "challenge_required", str(exc), exc.url, json_output=json_output
        )
        raise typer.Exit(code=CHALLENGE_EXIT_CODE) from exc
    except ReauthRequiredError as exc:
        _print_session_result(
            profile,
            "login_required",
            f"{exc} Run `vk-ai auth login {profile} --method qr` once.",
            None,
            json_output=json_output,
        )
        raise typer.Exit(code=REAUTH_EXIT_CODE) from exc
    except (SessionUnavailableError, ProfileLockedError) as exc:
        _print_session_result(
            profile,
            "unavailable",
            f"{exc} This is temporary; retry rather than logging in again.",
            None,
            json_output=json_output,
        )
        raise typer.Exit(code=UNAVAILABLE_EXIT_CODE) from exc
    except VKAIError as exc:
        if not json_output:
            raise
        _print_session_result(profile, "error", str(exc), None, json_output=True)
        raise typer.Exit(code=1) from exc
    detail = "The VK session is usable."
    if outcome.proxy_changed:
        detail += (
            " Note: this session was created behind a different proxy or IP;"
            " VK may ask for a verification."
        )
    _print_session_result(
        profile,
        outcome.stage.value,
        detail,
        None,
        json_output=json_output,
    )


def _print_session_result(
    profile: str,
    stage: str,
    detail: str,
    challenge_url: str | None,
    *,
    json_output: bool,
) -> None:
    if json_output:
        console.print_json(
            data={
                "profile": profile,
                "stage": stage,
                "detail": detail,
                "challenge_url": challenge_url,
            }
        )
        return
    console.print(f"[bold]{profile}[/bold]: {stage}")
    console.print(detail)
    if challenge_url:
        console.print(challenge_url, markup=False, highlight=False)


@auth_app.command("status")
def auth_status(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    _print_status(_auth().status(profile), json_output=json_output)


@auth_app.command("import-cookies")
def auth_import_cookies(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    source: Annotated[
        Path,
        typer.Option(
            "--file",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="JSON cookie export from a browser; never pass cookie values directly.",
        ),
    ],
    replace: Annotated[
        bool,
        typer.Option("--replace", help="Replace cookies already saved in this profile."),
    ] = False,
    check: Annotated[
        bool,
        typer.Option("--check/--no-check", help="Ask VK to validate the imported session."),
    ] = True,
) -> None:
    manager = _auth()
    count = manager.import_cookies(profile, source, replace=replace)
    console.print(f"Imported {count} VK cookies into [bold]{profile}[/bold].")
    if check:
        _print_status(manager.status(profile), json_output=False)


@auth_app.command("clear")
def auth_clear(profile: Annotated[str, typer.Argument(help="Local profile name.")]) -> None:
    _auth().clear(profile)
    console.print(f"Cleared local VK cookies for [bold]{profile}[/bold].")


@account_app.command("whoami")
def account_whoami(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    identity = AccountService(_profiles()).whoami(profile)
    if json_output:
        typer.echo(json.dumps(identity.model_dump(mode="json"), ensure_ascii=False))
    else:
        console.print(f"[bold]{identity.profile}[/bold]: VK user {identity.user_id}")


def _print_tracks(tracks: list[AudioTrack], *, json_output: bool) -> None:
    if json_output:
        typer.echo(
            json.dumps([item.model_dump(mode="json") for item in tracks], ensure_ascii=False)
        )
        return
    table = Table("ID", "Artist", "Title", "Duration", "URL")
    for item in tracks:
        minutes, seconds = divmod(item.duration, 60)
        table.add_row(
            f"{item.owner_id}_{item.id}",
            item.artist,
            item.title,
            f"{minutes}:{seconds:02d}",
            item.url or "—",
        )
    console.print(table)


def _print_albums(albums: list[AudioAlbum], *, json_output: bool) -> None:
    if json_output:
        typer.echo(
            json.dumps([item.model_dump(mode="json") for item in albums], ensure_ascii=False)
        )
        return
    table = Table("ID", "Artist", "Title", "Plays", "URL")
    for item in albums:
        table.add_row(
            f"{item.owner_id}_{item.id}",
            item.artist,
            item.title,
            str(item.plays) if item.plays is not None else "—",
            item.url or "—",
        )
    console.print(table)


@audio_app.command("list")
def audio_list(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[int | None, typer.Option("--owner-id")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
    offset: Annotated[int, typer.Option("--offset", min=0, max=5000)] = 0,
    include_url: Annotated[bool, typer.Option("--include-url")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    tracks = _audio().list_tracks(
        profile,
        owner_id=owner_id,
        limit=limit,
        offset=offset,
        include_url=include_url,
    )
    _print_tracks(tracks, json_output=json_output)


@audio_app.command("search")
def audio_search(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    query: Annotated[str, typer.Argument(help="Track or artist query.")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
    offset: Annotated[int, typer.Option("--offset", min=0, max=5000)] = 0,
    include_url: Annotated[bool, typer.Option("--include-url")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    tracks = _audio().search(
        profile,
        query,
        limit=limit,
        offset=offset,
        include_url=include_url,
    )
    _print_tracks(tracks, json_output=json_output)


@audio_app.command("albums")
def audio_albums(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[int | None, typer.Option("--owner-id")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
    offset: Annotated[int, typer.Option("--offset", min=0, max=5000)] = 0,
    include_url: Annotated[bool, typer.Option("--include-url")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    albums = _audio().list_albums(
        profile,
        owner_id=owner_id,
        limit=limit,
        offset=offset,
        include_url=include_url,
    )
    _print_albums(albums, json_output=json_output)


@audio_app.command("track")
def audio_track(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[
        int,
        typer.Option("--owner-id", help="Track owner ID; negative for communities."),
    ],
    audio_id: Annotated[int, typer.Option("--audio-id", help="Track ID.")],
    include_url: Annotated[bool, typer.Option("--include-url")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    track = _audio().get_track(
        profile,
        owner_id,
        audio_id,
        include_url=include_url,
    )
    _print_tracks([track], json_output=json_output)


@audio_app.command("post")
def audio_post(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[int, typer.Argument(help="Post owner ID; negative for communities.")],
    post_id: Annotated[int, typer.Argument(help="Post ID.")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
    include_url: Annotated[bool, typer.Option("--include-url")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    tracks = _audio().from_post(
        profile,
        owner_id,
        post_id,
        limit=limit,
        include_url=include_url,
    )
    _print_tracks(tracks, json_output=json_output)


@audio_app.command("popular")
def audio_popular(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
    offset: Annotated[int, typer.Option("--offset", min=0, max=5000)] = 0,
    include_url: Annotated[bool, typer.Option("--include-url")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    tracks = _audio().popular(
        profile,
        limit=limit,
        offset=offset,
        include_url=include_url,
    )
    _print_tracks(tracks, json_output=json_output)


@messages_app.command("list")
def messages_list(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
) -> None:
    items = _social().conversations(profile, limit=limit)
    _emit_model({"conversations": [item.model_dump(mode="json") for item in items]})


@messages_app.command("history")
def messages_history(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    peer_id: Annotated[int, typer.Option("--peer-id")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
) -> None:
    _emit_model(_social().message_history(profile, peer_id, limit=limit))


@messages_app.command("send")
def messages_send(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    peer_id: Annotated[int, typer.Option("--peer-id")],
    message: Annotated[str, typer.Option("--message")],
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    confirmed = _confirmed(yes, f"Send one message to VK peer {peer_id}?")
    _emit_model(_social().send_message(profile, peer_id, message, confirm=confirmed))


@wall_app.command("post")
def wall_post(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    message: Annotated[str, typer.Option("--message")],
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    confirmed = _confirmed(yes, "Create one text post on the authenticated account's wall?")
    _emit_model(_social().wall_post(profile, message, confirm=confirmed))


@wall_app.command("list")
def wall_list(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[int | None, typer.Option("--owner-id")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
) -> None:
    items = _social().wall_posts(profile, owner_id=owner_id, limit=limit)
    _emit_model({"posts": [item.model_dump(mode="json") for item in items]})


@wall_app.command("delete")
def wall_delete(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[int, typer.Option("--owner-id")],
    post_id: Annotated[int, typer.Option("--post-id")],
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    confirmed = _confirmed(yes, f"Delete wall post {owner_id}_{post_id}?")
    _emit_model(_social().wall_delete(profile, owner_id, post_id, confirm=confirmed))


@reactions_app.command("set")
def reactions_set(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[int, typer.Option("--owner-id")],
    post_id: Annotated[int, typer.Option("--post-id")],
    liked: Annotated[bool, typer.Option("--liked/--not-liked")],
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    confirmed = _confirmed(yes, f"Set reaction state for wall post {owner_id}_{post_id}?")
    _emit_model(_social().set_reaction(profile, owner_id, post_id, liked, confirm=confirmed))


@reactions_app.command("get")
def reactions_get(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    owner_id: Annotated[int, typer.Option("--owner-id")],
    post_id: Annotated[int, typer.Option("--post-id")],
) -> None:
    _emit_model(_social().reaction_state(profile, owner_id, post_id))


@friends_app.command("requests")
def friends_requests(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 20,
) -> None:
    items = _social().friend_requests(profile, limit=limit)
    _emit_model({"requests": [item.model_dump(mode="json") for item in items]})


@friends_app.command("respond")
def friends_respond(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    user_id: Annotated[int, typer.Option("--user-id")],
    accept: Annotated[bool, typer.Option("--accept/--decline")],
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    confirmed = _confirmed(yes, f"Respond to friend request from VK user {user_id}?")
    _emit_model(_social().respond_friend(profile, user_id, accept, confirm=confirmed))


@groups_app.command("get")
def groups_get(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    group: Annotated[str, typer.Option("--group")],
) -> None:
    _emit_model(_social().group_summary(profile, group))


@groups_app.command("membership")
def groups_membership(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    group: Annotated[str, typer.Option("--group")],
    joined: Annotated[bool, typer.Option("--joined/--left")],
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    confirmed = _confirmed(yes, f"Change membership for VK group {group}?")
    _emit_model(_social().set_group_membership(profile, group, joined, confirm=confirmed))


@mcp_app.command("serve")
def mcp_serve(
    allow_write: Annotated[
        bool,
        typer.Option(
            "--allow-write",
            help="Register typed write tools; every call still requires confirm=true.",
        ),
    ] = False,
) -> None:
    """Serve typed tools over stdio; authentication remains local to the CLI."""
    from vk_ai.mcp_server import build_server

    build_server(Settings.from_environment(), allow_write=allow_write).run()


@app.command("doctor")
def doctor(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit a sanitized machine-readable diagnostic report."),
    ] = False,
) -> None:
    settings = Settings.from_environment()
    # Created if missing, but never chmod-ed: the check below must report what is there.
    settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    report = build_doctor_report(
        settings.data_dir,
        profile_count=len(_profiles().list()),
        proxy_configured=settings.proxy is not None,
        proxy_auth_configured=settings.proxy is not None and settings.proxy.auth is not None,
    )
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=False))
        return
    table = Table("Check", "Value", "Result")
    table.add_row("Version", __version__, "ok")
    permission_check = report["data_dir_permissions_secure"]
    permission_result = "ok" if permission_check in {True, None} else "warning"
    table.add_row("Data directory", str(settings.data_dir), permission_result)
    table.add_row(
        "vk-api",
        str(report["vk_api_version"]),
        "ok" if report["vk_api_version"] != "missing" else "error",
    )
    table.add_row(
        "Proxy",
        "configured" if report["proxy_configured"] else "not configured",
        "ok",
    )
    console.print(table)


def main() -> None:
    try:
        load_local_environment()
        # click returns the exit code here instead of raising, so surface it ourselves.
        code = app(standalone_mode=False)
        if isinstance(code, int) and code != 0:
            raise SystemExit(code)
    except VKAIError as exc:
        error_console.print(f"[red]Error:[/red] {exc}")
        raise SystemExit(1) from None
    except TyperClickException as exc:
        exc.show()
        raise SystemExit(exc.exit_code) from None
    except typer.Exit as exc:
        raise SystemExit(exc.exit_code) from None
    except typer.Abort:
        error_console.print("Aborted.")
        raise SystemExit(1) from None
    except Exception as exc:
        if os.environ.get("VK_AI_DEBUG"):
            raise
        # The message may hold local paths; the type alone is safe to show.
        error_console.print(
            f"[red]Unexpected error:[/red] {type(exc).__name__}. "
            "Set VK_AI_DEBUG=1 to see the full traceback."
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
