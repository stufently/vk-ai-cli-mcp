from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer._click.utils import strip_ansi
from typer.testing import CliRunner

from vk_ai.audio.models import AudioTrack
from vk_ai.auth.lifecycle import SessionOutcome, SessionStage
from vk_ai.auth.models import AuthState, AuthStatus
from vk_ai.cli import CHALLENGE_EXIT_CODE, REAUTH_EXIT_CODE, UNAVAILABLE_EXIT_CODE, app
from vk_ai.exceptions import (
    ChallengeRequiredError,
    HumanActionRequiredError,
    RateLimitedError,
    ReauthRequiredError,
    SessionUnavailableError,
)

runner = CliRunner()


def test_version_option() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == "0.4.0"


def test_login_help_has_no_password_or_cookie_option() -> None:
    result = runner.invoke(
        app,
        ["auth", "login", "--help"],
        color=False,
        terminal_width=160,
    )
    assert result.exit_code == 0
    help_output = strip_ansi(result.stdout)
    assert "--password" not in help_output
    assert "--cookie" not in help_output
    assert "--method" in help_output
    assert "auto" in help_output
    assert "password" in help_output
    assert "qr" in help_output


def test_auto_login_reuses_an_authenticated_session_without_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAuthManager:
        def status(self, profile: str) -> AuthStatus:
            return AuthStatus(profile=profile, state=AuthState.AUTHENTICATED)

        def login(self, *_args: Any, **_kwargs: Any) -> AuthStatus:
            raise AssertionError("password login must not run for an authenticated session")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())
    monkeypatch.setattr(
        "vk_ai.cli._profiles",
        lambda: SimpleNamespace(get=lambda _profile: SimpleNamespace(login_hint=None)),
    )

    result = runner.invoke(
        app,
        ["auth", "login", "owner", "--method", "auto", "--accept-risk"],
    )

    assert result.exit_code == 0
    assert "authenticated" in result.stdout
    assert "password" not in result.stdout.casefold()


def test_auto_login_tries_password_once_then_falls_back_to_qr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password_calls = 0
    qr_calls: list[str] = []

    class FakeAuthManager:
        def status(self, profile: str) -> AuthStatus:
            return AuthStatus(profile=profile, state=AuthState.LOGGED_OUT)

        def login(self, *_args: Any, **_kwargs: Any) -> AuthStatus:
            nonlocal password_calls
            password_calls += 1
            raise RateLimitedError("VK rate-limited the login.")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())
    monkeypatch.setattr(
        "vk_ai.cli._profiles",
        lambda: SimpleNamespace(get=lambda _profile: SimpleNamespace(login_hint=None)),
    )
    monkeypatch.setattr(
        "vk_ai.cli._run_qr_login",
        lambda _manager, profile: qr_calls.append(profile),
    )

    result = runner.invoke(
        app,
        [
            "auth",
            "login",
            "owner",
            "--login",
            "owner@example.test",
            "--method",
            "auto",
            "--accept-risk",
        ],
        input="private-password\n",
    )

    assert result.exit_code == 0
    assert password_calls == 1
    assert qr_calls == ["owner"]
    assert "Falling back to QR" in result.stdout


def test_qr_login_method_does_not_prompt_for_a_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qr_calls: list[str] = []

    class FakeAuthManager:
        def status(self, profile: str) -> AuthStatus:
            return AuthStatus(profile=profile, state=AuthState.LOGGED_OUT)

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())
    monkeypatch.setattr(
        "vk_ai.cli._profiles",
        lambda: SimpleNamespace(get=lambda _profile: SimpleNamespace(login_hint=None)),
    )
    monkeypatch.setattr(
        "vk_ai.cli._run_qr_login",
        lambda _manager, profile: qr_calls.append(profile),
    )

    result = runner.invoke(
        app,
        ["auth", "login", "owner", "--method", "qr", "--accept-risk"],
    )

    assert result.exit_code == 0
    assert qr_calls == ["owner"]
    assert "password" not in result.stdout.casefold()


def test_password_login_method_does_not_fall_back_to_qr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAuthManager:
        def login(self, *_args: Any, **_kwargs: Any) -> AuthStatus:
            raise RateLimitedError("VK rate-limited the login.")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())
    monkeypatch.setattr(
        "vk_ai.cli._profiles",
        lambda: SimpleNamespace(get=lambda _profile: SimpleNamespace(login_hint=None)),
    )
    monkeypatch.setattr(
        "vk_ai.cli._run_qr_login",
        lambda _manager, _profile: pytest.fail("QR fallback must be disabled"),
    )

    result = runner.invoke(
        app,
        [
            "auth",
            "login",
            "owner",
            "--login",
            "owner@example.test",
            "--method",
            "password",
            "--accept-risk",
        ],
        input="private-password\n",
    )

    assert result.exit_code == 1
    assert isinstance(result.exception, RateLimitedError)


def test_import_cookies_uses_a_file_and_checks_the_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "cookies.json"
    source.write_text("[]", encoding="utf-8")
    calls: list[tuple[object, ...]] = []

    class FakeAuthManager:
        def import_cookies(self, profile: str, path: Path, *, replace: bool) -> int:
            calls.append(("import", profile, path, replace))
            return 2

        def status(self, profile: str) -> AuthStatus:
            calls.append(("status", profile))
            return AuthStatus(profile=profile, state=AuthState.AUTHENTICATED)

    manager = FakeAuthManager()
    monkeypatch.setattr("vk_ai.cli._auth", lambda: manager)

    result = runner.invoke(
        app,
        ["auth", "import-cookies", "owner", "--file", str(source), "--replace"],
    )

    assert result.exit_code == 0
    assert "Imported 2 VK cookies" in result.stdout
    assert "authenticated" in result.stdout
    assert calls == [("import", "owner", source.resolve(), True), ("status", "owner")]


def test_import_cookies_can_skip_online_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "cookies.json"
    source.write_text("[]", encoding="utf-8")
    checked = False

    class FakeAuthManager:
        def import_cookies(self, profile: str, path: Path, *, replace: bool) -> int:
            return 1

        def status(self, profile: str) -> AuthStatus:
            nonlocal checked
            checked = True
            return AuthStatus(profile=profile, state=AuthState.AUTHENTICATED)

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(
        app,
        ["auth", "import-cookies", "owner", "--file", str(source), "--no-check"],
    )

    assert result.exit_code == 0
    assert checked is False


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
    result = runner.invoke(
        app,
        ["doctor", "--json"],
        env={
            "VK_AI_DATA_DIR": str(tmp_path),
            "VK_AI_PROXY_URL": "socks5h://proxy.example:1080",
            "VK_AI_PROXY_USERNAME": "private-proxy-user",
            "VK_AI_PROXY_PASSWORD": "private-proxy-password",
        },
    )

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["app_version"] == "0.4.0"
    assert report["data_dir_source"] == "environment"
    assert report["profile_count"] == 0
    assert report["proxy_configured"] is True
    assert report["proxy_auth_configured"] is True
    serialized = result.stdout.casefold()
    assert str(tmp_path).casefold() not in serialized
    assert "password" not in serialized
    assert "cookie" not in serialized
    assert "token" not in serialized
    assert "private-proxy-user" not in serialized
    assert "private-proxy-password" not in serialized


def test_module_proxy_configuration_error_has_no_secret_or_traceback(tmp_path: Path) -> None:
    environment = os.environ.copy()
    environment["VK_AI_DATA_DIR"] = str(tmp_path)
    environment["VK_AI_PROXY_URL"] = "http://private-user:private-password@proxy.example:8080"

    result = subprocess.run(
        [sys.executable, "-m", "vk_ai", "doctor", "--json"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    output = f"{result.stdout}\n{result.stderr}".casefold()
    assert result.returncode == 1
    assert "keep proxy credentials out" in output
    assert "private-user" not in output
    assert "private-password" not in output
    assert "traceback" not in output
    assert "site-packages" not in output


def test_module_loads_proxy_from_local_dotenv(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    (tmp_path / ".env").write_text(
        f"VK_AI_DATA_DIR={data_dir}\n"
        "VK_AI_PROXY_URL=socks5h://proxy.example:1080\n"
        "VK_AI_PROXY_USERNAME=private-proxy-user\n"
        "VK_AI_PROXY_PASSWORD=private-proxy-password\n"
        "UNRELATED_SECRET=must-not-be-loaded\n",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    for name in (
        "VK_AI_DATA_DIR",
        "VK_AI_PROXY_URL",
        "VK_AI_PROXY_USERNAME",
        "VK_AI_PROXY_PASSWORD",
        "UNRELATED_SECRET",
    ):
        environment.pop(name, None)

    result = subprocess.run(
        [sys.executable, "-m", "vk_ai", "doctor", "--json"],
        check=False,
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=environment,
    )

    assert result.returncode == 0
    report = json.loads(result.stdout)
    assert report["proxy_configured"] is True
    assert report["proxy_auth_configured"] is True
    output = f"{result.stdout}\n{result.stderr}"
    assert "private-proxy-user" not in output
    assert "private-proxy-password" not in output
    assert "must-not-be-loaded" not in output


def test_track_accepts_negative_owner_id_as_option(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[tuple[str, int, int]] = []

    class FakeAudioService:
        def get_track(
            self,
            profile: str,
            owner_id: int,
            audio_id: int,
            *,
            include_url: bool,
        ) -> AudioTrack:
            requested.append((profile, owner_id, audio_id))
            return AudioTrack(
                id=audio_id,
                owner_id=owner_id,
                artist="Artist",
                title="Track",
                duration=60,
                url="https://audio.example" if include_url else None,
            )

    monkeypatch.setattr("vk_ai.cli._audio", FakeAudioService)

    result = runner.invoke(
        app,
        [
            "audio",
            "track",
            "personal",
            "--owner-id",
            "-123456789",
            "--audio-id",
            "987654321",
        ],
    )

    assert result.exit_code == 0
    assert requested == [("personal", -123456789, 987654321)]


@pytest.mark.parametrize(
    "arguments",
    [
        ["audio", "track", "personal", "-123456789", "987654321"],
        ["audio", "list", "personal", "--limit", "500"],
        ["profile", "show"],
        ["audio", "bogus", "personal"],
    ],
)
def test_module_usage_errors_have_no_traceback(
    tmp_path: Path,
    arguments: list[str],
) -> None:
    environment = os.environ.copy()
    environment["VK_AI_DATA_DIR"] = str(tmp_path)

    result = subprocess.run(
        [sys.executable, "-m", "vk_ai", *arguments],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    output = f"{result.stdout}\n{result.stderr}".casefold()
    assert result.returncode == 2
    assert "error:" in output
    assert "traceback" not in output
    assert "site-packages" not in output


def test_module_domain_error_has_standard_exit_code_and_no_traceback(tmp_path: Path) -> None:
    environment = os.environ.copy()
    environment["VK_AI_DATA_DIR"] = str(tmp_path)

    result = subprocess.run(
        [sys.executable, "-m", "vk_ai", "profile", "show", "missing"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    output = f"{result.stdout}\n{result.stderr}".casefold()
    assert result.returncode == 1
    assert "does not exist" in output
    assert "traceback" not in output
    assert "site-packages" not in output


def test_auto_login_does_not_retry_after_an_anti_bot_challenge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAuthManager:
        def status(self, profile: str) -> AuthStatus:
            return AuthStatus(profile=profile, state=AuthState.LOGGED_OUT)

        def login(self, *_args: Any, **_kwargs: Any) -> AuthStatus:
            raise HumanActionRequiredError(
                "VK requires an additional interactive verification.",
                url="https://id.vk.ru/not_robot_captcha?token=abc",
            )

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())
    monkeypatch.setattr(
        "vk_ai.cli._profiles",
        lambda: SimpleNamespace(get=lambda _profile: SimpleNamespace(login_hint=None)),
    )
    monkeypatch.setattr(
        "vk_ai.cli._run_qr_login",
        lambda _manager, _profile: pytest.fail("a challenge must not trigger another attempt"),
    )

    result = runner.invoke(
        app,
        ["auth", "login", "owner", "--login", "owner@example.test", "--accept-risk"],
        input="private-password\n",
    )

    assert result.exit_code != 0
    assert "not_robot_captcha" in result.stdout


def test_session_ensure_reports_a_usable_session(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeAuthManager:
        def ensure(self, profile: str) -> SessionOutcome:
            return SessionOutcome(profile=profile, stage=SessionStage.LIVE)

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(app, ["session", "ensure", "owner"])

    assert result.exit_code == 0
    assert "live" in result.stdout


def test_session_ensure_reports_a_renewed_session(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeAuthManager:
        def ensure(self, profile: str) -> SessionOutcome:
            return SessionOutcome(profile=profile, stage=SessionStage.RENEWED)

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(app, ["session", "ensure", "owner"])

    assert result.exit_code == 0
    assert "renewed" in result.stdout


def test_session_ensure_uses_a_distinct_exit_code_for_a_pending_challenge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAuthManager:
        def ensure(self, _profile: str) -> SessionOutcome:
            raise ChallengeRequiredError("verify", url="https://id.vk.ru/not_robot_captcha")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(app, ["session", "ensure", "owner"])

    assert result.exit_code == CHALLENGE_EXIT_CODE
    assert "not_robot_captcha" in result.stdout


def test_session_ensure_uses_a_distinct_exit_code_when_a_qr_login_is_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAuthManager:
        def ensure(self, _profile: str) -> SessionOutcome:
            raise ReauthRequiredError("The saved VK session expired.")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(app, ["session", "ensure", "owner"])

    assert result.exit_code == REAUTH_EXIT_CODE


def test_session_ensure_json_output_is_machine_readable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAuthManager:
        def ensure(self, _profile: str) -> SessionOutcome:
            raise ChallengeRequiredError("verify", url="https://id.vk.ru/not_robot_captcha")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(app, ["session", "ensure", "owner", "--json"])

    payload = json.loads(result.stdout)
    assert payload["stage"] == "challenge_required"
    assert payload["challenge_url"] == "https://id.vk.ru/not_robot_captcha"


def test_session_ensure_propagates_its_exit_code_through_the_real_entry_point(
    tmp_path: Path,
) -> None:
    # The Typer test runner uses standalone mode, which hides how main() exits.
    environment = {**os.environ, "VK_AI_DATA_DIR": str(tmp_path)}
    subprocess.run(
        [sys.executable, "-m", "vk_ai", "profile", "create", "owner"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )

    result = subprocess.run(
        [sys.executable, "-m", "vk_ai", "session", "ensure", "owner", "--json"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == REAUTH_EXIT_CODE
    assert json.loads(result.stdout)["stage"] == "login_required"


def test_session_ensure_separates_a_transient_failure_from_needing_a_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAuthManager:
        def ensure(self, _profile: str) -> SessionOutcome:
            raise SessionUnavailableError("VK is unreachable right now.")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(app, ["session", "ensure", "owner", "--json"])

    assert result.exit_code == UNAVAILABLE_EXIT_CODE
    assert json.loads(result.stdout)["stage"] == "unavailable"


def test_transient_failure_uses_a_different_code_than_reauth() -> None:
    assert UNAVAILABLE_EXIT_CODE != REAUTH_EXIT_CODE
    assert UNAVAILABLE_EXIT_CODE != CHALLENGE_EXIT_CODE


def test_session_exit_codes_do_not_collide_with_usage_errors() -> None:
    assert {CHALLENGE_EXIT_CODE, REAUTH_EXIT_CODE, UNAVAILABLE_EXIT_CODE}.isdisjoint({0, 1, 2})


def test_session_ensure_treats_a_busy_profile_as_retry_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vk_ai.exceptions import ProfileLockedError

    class FakeAuthManager:
        def ensure(self, _profile: str) -> SessionOutcome:
            raise ProfileLockedError("busy")

    monkeypatch.setattr("vk_ai.cli._auth", lambda: FakeAuthManager())

    result = runner.invoke(app, ["session", "ensure", "owner", "--json"])

    assert result.exit_code == UNAVAILABLE_EXIT_CODE
    assert json.loads(result.stdout)["stage"] == "unavailable"


def test_session_ensure_json_reports_other_errors_as_json(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["session", "ensure", "missing", "--json"],
        env={"VK_AI_DATA_DIR": str(tmp_path)},
    )

    assert result.exit_code == 1
    assert json.loads(result.stdout)["stage"] == "error"


def test_declining_a_write_prompt_aborts_without_a_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PreviewOnlySocial:
        def send_message(self, *_args: Any, confirm: bool) -> dict[str, Any]:
            assert confirm is False
            return {"action": "messages.send", "changed": False}

    monkeypatch.setattr("vk_ai.cli._social", lambda: PreviewOnlySocial())

    result = runner.invoke(
        app,
        ["messages", "send", "owner", "--peer-id", "42", "--message", "hi"],
        input="n\n",
    )

    assert result.exit_code == 1
    assert "messages.send" not in result.stdout


def test_unexpected_errors_print_no_traceback_or_path(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    environment = {**os.environ, "VK_AI_DATA_DIR": str(blocker / "data")}
    environment.pop("VK_AI_DEBUG", None)

    result = subprocess.run(
        [sys.executable, "-m", "vk_ai", "doctor"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert str(tmp_path) not in result.stderr
    assert "Unexpected error" in result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_doctor_reports_permissions_without_changing_them(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o755)
    data_dir.chmod(0o755)

    result = runner.invoke(app, ["doctor", "--json"], env={"VK_AI_DATA_DIR": str(data_dir)})

    assert json.loads(result.stdout)["data_dir_permissions_secure"] is False
    assert (data_dir.stat().st_mode & 0o777) == 0o755
