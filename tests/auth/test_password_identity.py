from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import vk_api.vk_api as vk_api_module

from vk_ai.auth.cookie_login import (
    PinnedWebLoginCredentials,
    build_cookie_api,
    pinned_credentials,
)
from vk_ai.identity import generate_device_identity


def test_password_login_swaps_in_the_pinned_credentials(tmp_path: Path) -> None:
    identity = generate_device_identity()
    api = build_cookie_api(
        login="owner",
        password="unused",
        cookie_file=str(tmp_path / "cookies.json"),
        identity=identity,
    )
    seen: list[Any] = []

    def fake_login() -> None:
        # Stands where vk_api constructs its credentials during the real login.
        seen.append(vk_api_module.WebLoginCredentials)

    api._vk_login = fake_login  # type: ignore[method-assign]
    api.check_sid = lambda: False  # type: ignore[method-assign]
    api._check_token = lambda: False  # type: ignore[method-assign]

    api.auth()

    assert seen and issubclass(seen[0], PinnedWebLoginCredentials)


def test_credentials_are_restored_after_the_login_attempt(tmp_path: Path) -> None:
    original = vk_api_module.WebLoginCredentials
    api = build_cookie_api(
        login="owner",
        password="unused",
        cookie_file=str(tmp_path / "cookies.json"),
        identity=generate_device_identity(),
    )

    def failing_login() -> None:
        raise RuntimeError("VK refused")

    api._vk_login = failing_login  # type: ignore[method-assign]
    api.check_sid = lambda: False  # type: ignore[method-assign]
    api._check_token = lambda: False  # type: ignore[method-assign]

    with contextlib.suppress(RuntimeError):
        api.auth()

    assert vk_api_module.WebLoginCredentials is original


WINDOW_INIT = (
    "<script>window.init = "
    '{"auth": {"host_app_id": "app", "access_token": "t", "anonymous_token": "a"},'
    ' "data": {"uuid": "server-uuid"}};</script>'
)


class StubJar:
    def set_cookie(self, _cookie: Any) -> None:
        return None


class StubSession:
    """Serves the sign-in page WebLoginCredentials parses during construction."""

    cookies = StubJar()

    def get(self, _url: str, **_kwargs: Any) -> Any:
        class Response:
            text = WINDOW_INIT

        return Response()


def test_swapped_credentials_report_the_pinned_device_and_uuid() -> None:
    identity = generate_device_identity()

    with pinned_credentials(identity):
        credentials = vk_api_module.WebLoginCredentials(StubSession())

    assert credentials.device_id == identity.device_id
    assert credentials.uuid == identity.uuid


def test_unpinned_credentials_still_use_the_server_uuid() -> None:
    credentials = vk_api_module.WebLoginCredentials(StubSession())

    assert credentials.uuid == "server-uuid"


def test_concurrent_pinning_never_leaves_a_foreign_class_installed() -> None:
    import threading

    original = vk_api_module.WebLoginCredentials
    identities = [generate_device_identity() for _ in range(6)]
    observed: list[str] = []
    barrier = threading.Barrier(len(identities))

    def run(identity: Any) -> None:
        barrier.wait()
        with pinned_credentials(identity):
            credentials = vk_api_module.WebLoginCredentials(StubSession())
            observed.append(credentials.device_id)

    threads = [threading.Thread(target=run, args=(item,)) for item in identities]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(observed) == sorted(item.device_id for item in identities)
    assert vk_api_module.WebLoginCredentials is original


def test_nested_pinning_on_one_thread_does_not_deadlock() -> None:
    # vk_api offers no per-instance seam; a reentrant guard must not self-lock.
    outer = generate_device_identity()
    inner = generate_device_identity()

    with pinned_credentials(outer):
        with pinned_credentials(inner):
            assert vk_api_module.WebLoginCredentials(StubSession()).device_id == inner.device_id
        assert vk_api_module.WebLoginCredentials(StubSession()).device_id == outer.device_id
