from __future__ import annotations

from typing import Any

from vk_ai.auth.qr_login import QrWebLogin
from vk_ai.identity import generate_device_identity


class FakeCredentials:
    api_version = "5.258"
    app_id = "first-party-web-app"
    anonymous_token = "anonymous-token"
    uuid = "abcdef"
    device_id = "credentials-device"


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.url = "https://vk.ru/"
        self.status_code = 200

    def json(self) -> object:
        return self.payload


class RecordingSession:
    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.cookies: list[Any] = []
        self.closed = False

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        data = kwargs.get("data", {})
        self.posts.append((url, data))
        if url.endswith("auth.getAuthCode"):
            return FakeResponse(
                {"response": {"auth_url": "https://id.vk.ru/qr", "auth_hash": "hash"}}
            )
        raise AssertionError(f"unexpected post to {url}")

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        raise AssertionError("no GET expected")

    def close(self) -> None:
        self.closed = True


def start_challenge(identity: Any) -> RecordingSession:
    session = RecordingSession()
    login = QrWebLogin(
        session_factory=lambda: session,
        credentials_factory=lambda _session: FakeCredentials(),
        identity=identity,
    )
    login._start(session)
    return session


def test_qr_start_reports_the_profile_device_name_not_the_tool_name() -> None:
    identity = generate_device_identity()

    session = start_challenge(identity)

    _url, data = session.posts[0]
    assert data["device_name"] == identity.device_name
    assert "vk-ai" not in str(data["device_name"]).casefold()


def test_qr_start_reports_the_stable_device_id() -> None:
    identity = generate_device_identity()

    session = start_challenge(identity)

    _url, data = session.posts[0]
    assert data["device_id"] == identity.device_id


def test_qr_login_builds_its_session_with_the_profile_identity() -> None:
    identity = generate_device_identity()
    seen: list[Any] = []

    def factory(**kwargs: Any) -> RecordingSession:
        seen.append(kwargs.get("identity"))
        return RecordingSession()

    QrWebLogin(session_factory=factory, identity=identity)._session_factory(identity=identity)

    assert seen == [identity]
