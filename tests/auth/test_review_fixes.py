from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr
from requests.cookies import create_cookie
from vk_api.utils import cookie_to_dict

from vk_ai.auth.manager import CookieAuthManager
from vk_ai.auth.renewal import probe_session
from vk_ai.exceptions import IdentityMismatchError, SessionUnavailableError
from vk_ai.identity import generate_device_identity
from vk_ai.profiles.manager import ProfileManager


class Response:
    def __init__(self, payload: Any, *, status_code: int = 200, url: str = "") -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = "{}"
        self.url = url or "https://vk.ru/feed2.php"

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class Client:
    def __init__(self, response: Response, jar: list[dict[str, Any]] | None = None) -> None:
        self.response = response
        self.jar = jar
        self.closed = False

    def request(self, _method: str, _path: str, **_kwargs: Any) -> Response:
        return self.response

    def cookie_records(self) -> list[dict[str, Any]]:
        return self.jar or []

    def close(self) -> None:
        self.closed = True


def record(value: str) -> dict[str, Any]:
    return dict(cookie_to_dict(create_cookie("remixsid", value, domain=".vk.ru")))


def saved_profile(tmp_path: Path, value: str = "old-session") -> tuple[ProfileManager, Any]:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    paths = profiles.paths("personal")
    paths.cookies.write_text(
        json.dumps({"schema_version": 1, "cookies": [record(value)]}), encoding="utf-8"
    )
    return profiles, paths


def stored_values(paths: Any) -> list[str]:
    payload = json.loads(paths.cookies.read_text(encoding="utf-8"))
    return [item["value"] for item in payload["cookies"]]


@pytest.mark.parametrize(
    "response",
    [
        Response(None, url="https://vk.ru/login?u=2&to=ZmVlZDIucGhw"),
        Response(None, status_code=401),
        Response(None, status_code=403),
    ],
)
def test_probe_treats_login_redirect_and_auth_errors_as_logged_out(
    tmp_path: Path, response: Response
) -> None:
    _, paths = saved_profile(tmp_path)
    client = Client(response)

    owner = probe_session(
        paths, generate_device_identity(), client_factory=lambda *_a, **_k: client
    )

    assert owner is None
    assert client.closed is True


def test_probe_persists_a_session_cookie_rotated_by_vk(tmp_path: Path) -> None:
    _, paths = saved_profile(tmp_path)
    client = Client(Response({"user": {"id": 7}}), jar=[record("rotated-session")])

    assert probe_session(paths, generate_device_identity(), client_factory=lambda *_a, **_k: client)

    assert stored_values(paths) == ["rotated-session"]


def test_probe_leaves_the_jar_untouched_when_nothing_rotated(tmp_path: Path) -> None:
    _, paths = saved_profile(tmp_path)
    before = paths.cookies.read_bytes()
    client = Client(Response({"user": {"id": 7}}), jar=[record("old-session")])

    probe_session(paths, generate_device_identity(), client_factory=lambda *_a, **_k: client)

    assert paths.cookies.read_bytes() == before


class PasswordApi:
    def __init__(self, cookie_file: str, new_value: str) -> None:
        self.token = None
        self.cookie_file = Path(cookie_file)
        self.new_value = new_value
        self.reauth: bool | None = None

    def auth(self, *, reauth: bool = False) -> None:
        self.reauth = reauth
        self.cookie_file.write_text(
            json.dumps({"schema_version": 1, "cookies": [record(self.new_value)]}),
            encoding="utf-8",
        )


def password_login(manager: CookieAuthManager) -> None:
    manager.login(
        "personal",
        "someone@example.test",
        SecretStr("secret"),
        lambda: "000000",
        lambda _u, _i, _c: "answer",
    )


def test_password_login_for_another_account_restores_the_saved_session(tmp_path: Path) -> None:
    profiles, paths = saved_profile(tmp_path)
    profiles.save(profiles.get("personal").model_copy(update={"owner_id": 1}))
    apis: list[PasswordApi] = []

    def factory(**kwargs: Any) -> PasswordApi:
        apis.append(PasswordApi(kwargs["cookie_file"], "other-account"))
        return apis[-1]

    manager = CookieAuthManager(
        profiles,
        api_factory=factory,  # type: ignore[arg-type]
        owner_reader=lambda _api: 2,
    )

    with pytest.raises(IdentityMismatchError):
        password_login(manager)

    assert apis[0].reauth is True
    assert stored_values(paths) == ["old-session"]


def test_password_login_records_the_owner_of_a_new_profile(tmp_path: Path) -> None:
    profiles, paths = saved_profile(tmp_path)
    manager = CookieAuthManager(
        profiles,
        api_factory=lambda **kw: PasswordApi(kw["cookie_file"], "fresh"),  # type: ignore[arg-type]
        owner_reader=lambda _api: 42,
    )

    password_login(manager)

    assert profiles.get("personal").owner_id == 42
    assert stored_values(paths) == ["fresh"]


def test_unverifiable_password_login_is_rolled_back(tmp_path: Path) -> None:
    profiles, paths = saved_profile(tmp_path)

    def broken_reader(_api: Any) -> int:
        raise OSError("network down")

    manager = CookieAuthManager(
        profiles,
        api_factory=lambda **kw: PasswordApi(kw["cookie_file"], "fresh"),  # type: ignore[arg-type]
        owner_reader=broken_reader,
    )

    with pytest.raises(SessionUnavailableError):
        password_login(manager)

    assert stored_values(paths) == ["old-session"]


def test_status_respects_the_challenge_backoff_without_calling_vk(tmp_path: Path) -> None:
    from vk_ai.auth.lifecycle import SESSION_STATE_FILENAME
    from vk_ai.auth.models import AuthState
    from vk_ai.auth.session_state import SessionState, SessionStateStore

    profiles, paths = saved_profile(tmp_path)
    store = SessionStateStore(paths.directory / SESSION_STATE_FILENAME)
    store.save(SessionState().with_challenge("https://id.vk.ru/not_robot_captcha?x=1"))

    def no_network(**_kwargs: Any) -> Any:
        raise AssertionError("status must not reach VK during the backoff")

    status = CookieAuthManager(profiles, api_factory=no_network).status("personal")

    assert status.state is AuthState.CHALLENGE_REQUIRED


def test_invalid_session_state_error_does_not_chain_the_secret_input(tmp_path: Path) -> None:
    from vk_ai.auth.session_state import SessionStateStore
    from vk_ai.exceptions import SessionDataError

    path = tmp_path / "session.json"
    path.write_text(json.dumps({"access_token": ["vk1.a.secret-token"]}), encoding="utf-8")

    with pytest.raises(SessionDataError) as caught:
        SessionStateStore(path).load()

    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


def test_password_login_keeps_cookies_rotated_by_the_owner_check(tmp_path: Path) -> None:
    import requests

    from vk_ai.auth.cookie_store import SecureCookieConfig

    profiles, paths = saved_profile(tmp_path)

    class RotatingApi(PasswordApi):
        def __init__(self, cookie_file: str) -> None:
            super().__init__(cookie_file, "fresh")
            self.http = SimpleNamespace(cookies=requests.cookies.RequestsCookieJar())
            self.storage = SecureCookieConfig("personal", filename=cookie_file)

    def rotate(api: Any) -> int:
        api.http.cookies.set("remixsid", "rotated-by-owner-check", domain=".vk.ru")
        return 5

    manager = CookieAuthManager(
        profiles,
        api_factory=lambda **kw: RotatingApi(kw["cookie_file"]),  # type: ignore[arg-type]
        owner_reader=rotate,
    )

    password_login(manager)

    assert stored_values(paths) == ["rotated-by-owner-check"]


@pytest.mark.parametrize("status_code", [429, 502])
def test_owner_check_outage_is_reported_as_unavailable(status_code: int) -> None:
    from vk_ai.auth.manager import read_api_owner

    api = SimpleNamespace(
        http=SimpleNamespace(get=lambda _url: Response(None, status_code=status_code))
    )

    with pytest.raises(SessionUnavailableError):
        read_api_owner(api)  # type: ignore[arg-type]
