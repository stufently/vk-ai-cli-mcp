from __future__ import annotations

import json
import os
import stat
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated, cast

import typer
from pydantic import SecretStr
from rich.console import Console
from rich.table import Table

from vk_ai.auth import AuthStatus, CookieAuthManager
from vk_ai.config import Settings
from vk_ai.exceptions import VKAIError
from vk_ai.profiles import ProfileManager
from vk_ai.version import __version__

app = typer.Typer(help="Manage cookie-first VK account automation profiles.", no_args_is_help=True)
profile_app = typer.Typer(help="Create and manage local profiles.")
auth_app = typer.Typer(help="Log in to VK web sessions without a VK Developers app.")
app.add_typer(profile_app, name="profile")
app.add_typer(auth_app, name="auth")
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

    def captcha_provider(url: str) -> str:
        console.print(f"Open this VK captcha: {url}")
        return cast(str, typer.prompt("Captcha answer"))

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


@app.command("doctor")
def doctor() -> None:
    settings = Settings.from_environment()
    settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(settings.data_dir, 0o700)
    mode = stat.S_IMODE(settings.data_dir.stat().st_mode)
    try:
        dependency_version = version("vk-api")
    except PackageNotFoundError:
        dependency_version = "missing"
    table = Table("Check", "Value", "Result")
    table.add_row("Version", __version__, "ok")
    table.add_row("Data directory", str(settings.data_dir), "ok" if mode == 0o700 else "warning")
    table.add_row(
        "vk-api", dependency_version, "ok" if dependency_version != "missing" else "error"
    )
    console.print(table)


def main() -> None:
    try:
        app(standalone_mode=False)
    except VKAIError as exc:
        error_console.print(f"[red]Error:[/red] {exc}")
        raise SystemExit(2) from None
    except typer.Exit as exc:
        raise SystemExit(exc.exit_code) from None
    except typer.Abort:
        error_console.print("Aborted.")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
