from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from platformdirs import user_data_path

from vk_ai.constants import APP_NAME
from vk_ai.exceptions import ConfigurationError

PROXY_URL_ENV = "VK_AI_PROXY_URL"
PROXY_USERNAME_ENV = "VK_AI_PROXY_USERNAME"
PROXY_PASSWORD_ENV = "VK_AI_PROXY_PASSWORD"
ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks5", "socks5h"})
PROXY_ENV_NAMES = (PROXY_URL_ENV, PROXY_USERNAME_ENV, PROXY_PASSWORD_ENV)
LOCAL_ENV_NAMES = ("VK_AI_DATA_DIR", *PROXY_ENV_NAMES)


def load_local_environment(path: Path | None = None) -> bool:
    """Load supported VK_AI settings from a local .env without overriding the process."""
    env_path = path if path is not None else Path.cwd() / ".env"
    if not env_path.is_file():
        return False
    try:
        values = dotenv_values(env_path)
    except (OSError, UnicodeError) as exc:
        raise ConfigurationError("Unable to read the local .env configuration file.") from exc
    # The proxy settings are one unit: mixing a URL from the process with credentials from
    # .env would send one proxy's password to another proxy.
    proxy_from_process = any(name in os.environ for name in PROXY_ENV_NAMES)
    for name in LOCAL_ENV_NAMES:
        if proxy_from_process and name in PROXY_ENV_NAMES:
            continue
        value = values.get(name)
        if value is not None:
            os.environ.setdefault(name, value)
    return True


@dataclass(frozen=True, slots=True)
class ProxySettings:
    url: str = field(repr=False)
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)

    @property
    def auth(self) -> tuple[str, str] | None:
        if self.username is None or self.password is None:
            return None
        return self.username, self.password


def _proxy_from_environment() -> ProxySettings | None:
    raw_url = os.environ.get(PROXY_URL_ENV)
    username = os.environ.get(PROXY_USERNAME_ENV)
    password = os.environ.get(PROXY_PASSWORD_ENV)
    url = raw_url.strip() if raw_url else ""
    credentials_present = username is not None or password is not None
    if not url:
        if credentials_present:
            raise ConfigurationError(
                f"{PROXY_URL_ENV} is required when proxy credentials are configured."
            )
        return None
    if len(url) > 2048 or _has_control_character(url):
        raise ConfigurationError(f"{PROXY_URL_ENV} has an invalid value.")

    try:
        parsed = urlsplit(url)
        parsed_port = parsed.port
    except ValueError as exc:
        raise ConfigurationError(f"{PROXY_URL_ENV} has an invalid host or port.") from exc
    if parsed.scheme.casefold() not in ALLOWED_PROXY_SCHEMES:
        raise ConfigurationError(f"{PROXY_URL_ENV} must use http, https, socks5 or socks5h.")
    if parsed.hostname is None or parsed_port is None:
        raise ConfigurationError(f"{PROXY_URL_ENV} must include a host and port.")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigurationError(
            f"Keep proxy credentials out of {PROXY_URL_ENV}; use the separate username and "
            "password variables."
        )
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ConfigurationError(f"{PROXY_URL_ENV} must not contain a path, query or fragment.")

    if (username is None) != (password is None):
        raise ConfigurationError(
            f"Set both {PROXY_USERNAME_ENV} and {PROXY_PASSWORD_ENV}, or neither."
        )
    if username is not None and password is not None:
        if not username or not password:
            raise ConfigurationError("Proxy username and password must not be empty.")
        if any(
            len(value) > 1024 or _has_control_character(value) for value in (username, password)
        ):
            raise ConfigurationError("Proxy username or password has an invalid value.")
    return ProxySettings(url=url, username=username, password=password)


def _has_control_character(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path
    proxy: ProxySettings | None = field(default=None, repr=False)

    @classmethod
    def from_environment(cls) -> Settings:
        override = os.environ.get("VK_AI_DATA_DIR")
        data_dir = Path(override).expanduser() if override else user_data_path(APP_NAME)
        return cls(data_dir=data_dir.resolve(), proxy=_proxy_from_environment())


def proxy_fingerprint() -> str | None:
    """Identify the egress a session was created on, without storing credentials."""
    proxy = Settings.from_environment().proxy
    if proxy is None:
        return None
    parsed = urlsplit(proxy.url)
    return f"{parsed.hostname}:{parsed.port}" if parsed.hostname else None
