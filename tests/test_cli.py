from __future__ import annotations

from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()


def test_version_option() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == "0.1.0"


def test_login_help_has_no_password_or_cookie_option() -> None:
    result = runner.invoke(app, ["auth", "login", "--help"])
    assert result.exit_code == 0
    assert "--password" not in result.stdout
    assert "--cookie" not in result.stdout
