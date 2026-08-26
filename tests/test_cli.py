from __future__ import annotations

from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()


def test_version_option() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == "0.2.0"


def test_login_help_has_no_password_or_cookie_option() -> None:
    result = runner.invoke(app, ["auth", "login", "--help"])
    assert result.exit_code == 0
    assert "--password" not in result.stdout
    assert "--cookie" not in result.stdout


def test_root_help_lists_cookie_actions_and_mcp() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for group in ("profile", "auth", "account", "audio", "doctor", "mcp"):
        assert group in result.stdout


def test_mcp_help_has_no_write_or_authentication_commands() -> None:
    result = runner.invoke(app, ["mcp", "--help"])
    assert result.exit_code == 0
    assert "serve" in result.stdout
    assert "login" not in result.stdout
    assert "send" not in result.stdout
