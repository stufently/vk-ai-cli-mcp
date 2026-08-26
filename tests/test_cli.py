from __future__ import annotations

import json
from pathlib import Path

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


def test_doctor_json_is_sanitized(tmp_path: Path) -> None:
    result = runner.invoke(app, ["doctor", "--json"], env={"VK_AI_DATA_DIR": str(tmp_path)})

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["app_version"] == "0.2.0"
    assert report["data_dir_source"] == "environment"
    assert report["profile_count"] == 0
    serialized = result.stdout.casefold()
    assert str(tmp_path).casefold() not in serialized
    assert "password" not in serialized
    assert "cookie" not in serialized
    assert "token" not in serialized
