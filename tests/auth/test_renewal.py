from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
import requests
from requests.cookies import create_cookie
from vk_api.utils import cookie_to_dict

from vk_ai.auth.manager import CookieAuthManager
from vk_ai.auth.renewal import detect_challenge, probe_session, renew_session
from vk_ai.auth.session_state import SessionState, SessionStateStore
from vk_ai.exceptions import HumanActionRequiredError, SessionUnavailableError
from vk_ai.identity import generate_device_identity
from vk_ai.profiles.manager import ProfileManager

CHALLENGE_BODY = (
    '{"error":{"error_code":14,"error_type":"need_captcha"},'
    '"redirect":"https://id.vk.ru/not_robot_captcha?token=abc"}'
)


class FakeResponse:
    def __init__(self, payload: Any, *, status_code: int = 200, text: str = "") -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = text or "{}"
        self.url = "https://vk.ru/feed2.php"

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeClient:
    def __init__(self, response: Any) -> None:
        self._response = response
        self.requests: list[tuple[str, str]] = []

    def request(self, method: str, path: str, **_kwargs: Any) -> Any:
        self.requests.append((method, path))
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def probe(paths: Any, client: FakeClient) -> int | None:
    return probe_session(
        paths,
        generate_device_identity(),
        client_factory=lambda *_a, **_k: client,
    )


def paths_for(tmp_path: Path) -> Any:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    p = profiles.paths("personal")
    p.cookies.write_text('{"schema_version": 1, "cookies": []}', encoding="utf-8")
    return p


def test_probe_reports_the_authenticated_owner(tmp_path: Path) -> None:
    client = FakeClient(FakeResponse({"user": {"id": 12345}}))

    assert probe(paths_for(tmp_path), client) == 12345
    assert client.requests == [("GET", "/feed2.php")]


def test_probe_reports_a_logged_out_session(tmp_path: Path) -> None:
    client = FakeClient(FakeResponse({"user": {"id": 0}}))

    assert probe(paths_for(tmp_path), client) is None


def test_probe_treats_a_transport_failure_as_unknown_not_dead(tmp_path: Path) -> None:
    client = FakeClient(requests.RequestException("network down"))

    with pytest.raises(requests.RequestException):
        probe(paths_for(tmp_path), client)


@pytest.mark.parametrize("status_code", [408, 429, 500, 502, 503, 504])
def test_probe_reports_transient_http_failures_as_unavailable(
    tmp_path: Path, status_code: int
) -> None:
    client = FakeClient(FakeResponse({}, status_code=status_code))

    with pytest.raises(SessionUnavailableError):
        probe(paths_for(tmp_path), client)


def test_probe_surfaces_a_challenge_instead_of_reporting_death(tmp_path: Path) -> None:
    client = FakeClient(FakeResponse({}, status_code=200, text=CHALLENGE_BODY))

    with pytest.raises(HumanActionRequiredError) as raised:
        probe(paths_for(tmp_path), client)

    assert raised.value.url == "https://id.vk.ru/not_robot_captcha?token=abc"


def test_detect_challenge_ignores_ordinary_bodies() -> None:
    assert detect_challenge('{"user":{"id":1}}') is None


def test_detect_challenge_finds_the_not_robot_url() -> None:
    assert detect_challenge(CHALLENGE_BODY) == "https://id.vk.ru/not_robot_captcha?token=abc"


def test_detect_challenge_reports_captcha_without_a_url() -> None:
    assert detect_challenge('{"error_type":"need_captcha"}') == ""


class FakeSession:
    def __init__(self, payload: Any, cookies: list[Any] | None = None) -> None:
        self.payload = payload
        self.cookies = cookies or []
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.closed = False

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.posts.append((url, kwargs.get("data", {})))
        return FakeResponse(self.payload)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        return FakeResponse(self.payload)

    def close(self) -> None:
        self.closed = True


def test_renewal_without_a_stored_token_returns_nothing(tmp_path: Path) -> None:
    session = FakeSession({"type": "okay"})

    result = renew_session(
        paths_for(tmp_path),
        generate_device_identity(),
        SessionState(),
        session_factory=lambda **_k: session,
    )

    assert result == []
    assert session.posts == []


def test_renewal_returns_nothing_when_vk_creates_no_session(tmp_path: Path) -> None:
    session = FakeSession({"type": "okay", "data": {}}, cookies=[])

    result = renew_session(
        paths_for(tmp_path),
        generate_device_identity(),
        SessionState(access_token="stored"),
        session_factory=lambda **_k: session,
    )

    assert result == []
    assert session.closed is True


def test_renewal_sends_the_stored_token_to_the_web_token_endpoint(tmp_path: Path) -> None:
    session = FakeSession({"type": "okay", "data": {}})

    renew_session(
        paths_for(tmp_path),
        generate_device_identity(),
        SessionState(access_token="stored"),
        session_factory=lambda **_k: session,
    )

    url, data = session.posts[0]
    assert "web_token" in url
    assert data["access_token"] == "stored"


def cookie_record(value: str) -> dict[str, Any]:
    record = cookie_to_dict(create_cookie("remixsid", value, domain=".vk.ru", path="/"))
    return cast(dict[str, Any], record)


def paths_with_cookie(tmp_path: Path, value: str) -> Any:
    profiles = ProfileManager(tmp_path)
    profiles.create("personal")
    p = profiles.paths("personal")
    p.cookies.write_text(
        json.dumps({"schema_version": 1, "cookies": [cookie_record(value)]}),
        encoding="utf-8",
    )
    return p


class JarSession:
    """Session whose cookie jar keeps whatever was loaded into it, like the real one."""

    class Jar(list):  # type: ignore[type-arg]
        def set_cookie(self, cookie: Any) -> None:
            self.append(cookie)

    def __init__(self, issues: str | None = None, *, response: FakeResponse | None = None) -> None:
        self.jar = JarSession.Jar()
        self.issues = issues
        self.cookies = self.jar
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.closed = False
        self.response = response or FakeResponse({"type": "okay"})

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.posts.append((url, kwargs.get("data", {})))
        if self.issues is not None:
            self.jar.clear()
            self.jar.append(create_cookie("remixsid", self.issues, domain=".vk.ru", path="/"))
        return self.response

    def close(self) -> None:
        self.closed = True


def test_renewal_rejects_a_stale_cookie_vk_never_replaced(tmp_path: Path) -> None:
    # The old cookie is loaded into the jar to authenticate the exchange; finding it
    # again afterwards must not be mistaken for a renewed session.
    session = JarSession(issues=None)

    result = renew_session(
        paths_with_cookie(tmp_path, "expired-session"),
        generate_device_identity(),
        SessionState(access_token="stored"),
        session_factory=lambda **_k: session,
    )

    assert result == []


def test_renewal_accepts_a_genuinely_new_cookie(tmp_path: Path) -> None:
    session = JarSession(issues="fresh-session")

    result = renew_session(
        paths_with_cookie(tmp_path, "expired-session"),
        generate_device_identity(),
        SessionState(access_token="stored"),
        session_factory=lambda **_k: session,
    )

    assert [record["value"] for record in result if record["name"] == "remixsid"] == [
        "fresh-session"
    ]


def test_renewal_sends_the_stable_device_id(tmp_path: Path) -> None:
    session = JarSession(issues="fresh-session")
    identity = generate_device_identity()

    renew_session(
        paths_with_cookie(tmp_path, "expired"),
        identity,
        SessionState(access_token="stored"),
        session_factory=lambda **_k: session,
    )

    assert session.posts[0][1]["device_id"] == identity.device_id


@pytest.mark.parametrize("status_code", [408, 429, 500, 502, 503, 504])
@pytest.mark.parametrize("issues", [None, "new-but-unverified-cookie"])
def test_renewal_reports_transient_http_failures_and_closes_the_connection(
    tmp_path: Path, status_code: int, issues: str | None
) -> None:
    session = JarSession(issues=issues, response=FakeResponse({}, status_code=status_code))

    with pytest.raises(SessionUnavailableError):
        renew_session(
            paths_with_cookie(tmp_path, "expired-session"),
            generate_device_identity(),
            SessionState(access_token="stored"),
            session_factory=lambda **_k: session,
        )

    assert len(session.posts) == 1
    assert session.closed is True


@pytest.mark.parametrize("phase", ["probe", "renewal", "verification"])
def test_ensure_preserves_saved_session_on_transient_http_failure(
    tmp_path: Path, phase: str
) -> None:
    paths = paths_with_cookie(tmp_path, "original-session")
    profiles = ProfileManager(tmp_path)
    store = SessionStateStore(paths.directory / "session.json")
    store.save(SessionState(access_token="stored-token"))
    originals = {path: path.read_bytes() for path in (paths.cookies, paths.metadata, store.path)}
    unavailable = FakeResponse({}, status_code=503)
    responses = [unavailable] if phase == "probe" else [FakeResponse({"user": {"id": 0}})]
    if phase == "verification":
        responses.append(unavailable)
    session = JarSession(
        issues="fresh-session" if phase == "verification" else None,
        response=unavailable if phase == "renewal" else None,
    )

    def prober(profile_paths: Any, identity: Any) -> int | None:
        return probe_session(
            profile_paths,
            identity,
            client_factory=lambda *_a, **_k: FakeClient(responses.pop(0)),
        )

    def refresher(profile_paths: Any, identity: Any, state: SessionState) -> list[dict[str, Any]]:
        return renew_session(profile_paths, identity, state, session_factory=lambda **_k: session)

    with pytest.raises(SessionUnavailableError):
        CookieAuthManager(profiles).ensure("personal", prober=prober, refresher=refresher)

    assert {path: path.read_bytes() for path in originals} == originals
    assert len(session.posts) == (0 if phase == "probe" else 1)
