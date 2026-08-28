from __future__ import annotations

from pathlib import Path

import pytest

from vk_ai.config import Settings
from vk_ai.exceptions import ConfigurationError


def test_settings_load_proxy_and_separate_authentication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VK_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VK_AI_PROXY_URL", "socks5h://proxy.example:1080")
    monkeypatch.setenv("VK_AI_PROXY_USERNAME", "proxy-user")
    monkeypatch.setenv("VK_AI_PROXY_PASSWORD", "proxy-password")

    settings = Settings.from_environment()

    assert settings.proxy is not None
    assert settings.proxy.url == "socks5h://proxy.example:1080"
    assert settings.proxy.auth == ("proxy-user", "proxy-password")
    assert "proxy-user" not in repr(settings)
    assert "proxy-password" not in repr(settings)
    assert "proxy-user" not in repr(settings.proxy)
    assert "proxy-password" not in repr(settings.proxy)


def test_settings_allow_proxy_without_authentication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VK_AI_PROXY_URL", "http://127.0.0.1:8080")

    settings = Settings.from_environment()

    assert settings.proxy is not None
    assert settings.proxy.auth is None


@pytest.mark.parametrize(
    ("environment", "message"),
    [
        ({"VK_AI_PROXY_USERNAME": "user", "VK_AI_PROXY_PASSWORD": "secret"}, "URL"),
        ({"VK_AI_PROXY_URL": "ftp://proxy.example:21"}, "must use"),
        ({"VK_AI_PROXY_URL": "http://proxy.example"}, "host and port"),
        ({"VK_AI_PROXY_URL": "http://user:secret@proxy.example:8080"}, "separate"),
        ({"VK_AI_PROXY_URL": "http://proxy.example:8080/path"}, "path"),
        (
            {"VK_AI_PROXY_URL": "http://proxy.example:8080", "VK_AI_PROXY_USERNAME": "user"},
            "both",
        ),
    ],
)
def test_settings_reject_invalid_proxy_configuration(
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    message: str,
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(ConfigurationError, match=message) as captured:
        Settings.from_environment()

    serialized = str(captured.value)
    assert "secret" not in serialized
    assert "proxy-user" not in serialized
