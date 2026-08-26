from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Annotated, cast

import typer
from pydantic import SecretStr
from rich.console import Console
from rich.table import Table
from typer._click import ClickException as TyperClickException

from vk_ai.account import AccountService
from vk_ai.audio import AudioAlbum, AudioTrack, CookieAudioService
from vk_ai.auth import AuthStatus, CookieAuthManager
from vk_ai.config import Settings
from vk_ai.diagnostics import build_doctor_report
from vk_ai.exceptions import VKAIError
from vk_ai.profiles import ProfileManager
from vk_ai.version import __version__

app = typer.Typer(help="Manage cookie-first VK account automation profiles.", no_args_is_help=True)
profile_app = typer.Typer(help="Create and manage local profiles.")
auth_app = typer.Typer(help="Log in to VK web sessions without a VK Developers app.")
account_app = typer.Typer(help="Inspect the authenticated VK account.")
audio_app = typer.Typer(help="Read VK audio through the web session.")
mcp_app = typer.Typer(help="Run the read-only MCP server.")
app.add_typer(profile_app, name="profile")
app.add_typer(auth_app, name="auth")
app.add_typer(account_app, name="account")
app.add_typer(audio_app, name="audio")
app.add_typer(mcp_app, name="mcp")
console = Console()
error_console = Console(stderr=True)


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
) -> None:
    metadata = _profiles().get(profile)
    if not accept_risk:
        console.print(
            "[yellow]This uses VK's unofficial web login. "
            "VK can change it or restrict the account.[/yellow]"
        )
        if not typer.confirm("Continue?"):
            raise typer.Abort()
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

    status = _auth().login(profile, login_value, password, otp_provider, captcha_provider)
    _print_status(status, json_output=False)


@auth_app.command("status")
def auth_status(
    profile: Annotated[str, typer.Argument(help="Local profile name.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    _print_status(_auth().status(profile), json_output=json_output)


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


@mcp_app.command("serve")
def mcp_serve() -> None:
    """Serve read-only tools over stdio; authentication remains local to the CLI."""
    from vk_ai.mcp_server import build_server

    build_server(Settings.from_environment()).run()


@app.command("doctor")
def doctor(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit a sanitized machine-readable diagnostic report."),
    ] = False,
) -> None:
    settings = Settings.from_environment()
    settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(settings.data_dir, 0o700)
    report = build_doctor_report(settings.data_dir, profile_count=len(_profiles().list()))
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
    console.print(table)


def main() -> None:
    try:
        app(standalone_mode=False)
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


if __name__ == "__main__":
    main()
