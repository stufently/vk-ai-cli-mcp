from __future__ import annotations

import os
from pathlib import Path

import pytest

from vk_ai.config import LOCAL_ENV_NAMES, Settings, load_local_environment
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


def test_load_local_environment_only_loads_supported_names(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in LOCAL_ENV_NAMES:
        monkeypatch.setenv(name, "temporary-test-value")
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "VK_AI_PROXY_URL=socks5h://proxy.example:1080\n"
        "VK_AI_PROXY_USERNAME=proxy-user\n"
        "VK_AI_PROXY_PASSWORD='proxy password'\n"
        "UNRELATED_SECRET=must-not-be-loaded\n",
        encoding="utf-8",
    )

    assert load_local_environment(env_file) is True

    settings = Settings.from_environment()
    assert settings.proxy is not None
    assert settings.proxy.auth == ("proxy-user", "proxy password")
    assert "UNRELATED_SECRET" not in os.environ


def test_process_environment_overrides_local_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VK_AI_PROXY_URL", "http://process-proxy.example:8080")
    env_file = tmp_path / ".env"
    env_file.write_text("VK_AI_PROXY_URL=http://file-proxy.example:3128\n", encoding="utf-8")

    assert load_local_environment(env_file) is True

    settings = Settings.from_environment()
    assert settings.proxy is not None
    assert settings.proxy.url == "http://process-proxy.example:8080"


def test_load_local_environment_accepts_missing_file(tmp_path: Path) -> None:
    assert load_local_environment(tmp_path / ".env") is False


def test_load_local_environment_rejects_non_utf8_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"VK_AI_PROXY_PASSWORD=\xff\n")

    with pytest.raises(ConfigurationError, match="Unable to read"):
        load_local_environment(env_file)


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


def test_process_proxy_url_never_inherits_credentials_from_local_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in LOCAL_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VK_AI_PROXY_URL", "http://other-proxy.example:8080")
    env_file = tmp_path / ".env"
    env_file.write_text(
        "VK_AI_DATA_DIR=/tmp/from-dotenv\n"
        "VK_AI_PROXY_URL=socks5h://proxy.example:1080\n"
        "VK_AI_PROXY_USERNAME=proxy-user\n"
        "VK_AI_PROXY_PASSWORD=proxy-password\n",
        encoding="utf-8",
    )

    assert load_local_environment(env_file) is True

    settings = Settings.from_environment()
    assert settings.proxy is not None
    assert settings.proxy.url == "http://other-proxy.example:8080"
    assert settings.proxy.auth is None
    assert os.environ["VK_AI_DATA_DIR"] == "/tmp/from-dotenv"
