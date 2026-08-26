# vk-ai-cli-mcp Implementation Plan

> **SUPERSEDED:** этот API/OAuth-first план сохранён только как историческая справка. Реализацию
> вести по
> [`2026-08-26-vk-browser-account-automation.md`](2026-08-26-vk-browser-account-automation.md).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Собрать production-ready CLI и MCP-сервер для VK API, где CLI и MCP — тонкие адаптеры над одним общим service layer и одним `VKClient`.

**Architecture:** Слои `api/` (HTTP-ядро), `auth/` (токены и OAuth), `registry/` (метаданные методов), `services/` (бизнес-логика, чистый async), `commands/` (Typer+Rich) и `mcp_server/` (MCP SDK v2). `services/` не знает ни про Typer, ни про MCP. Реестр методов — единый источник правды для MCP-политики read/write, справки по методам и подсказок о требуемом типе токена.

**Tech Stack:** Python 3.12+ (dev на 3.14), uv, Typer, Rich, httpx 0.28, Pydantic v2, platformdirs, keyring, mcp>=2.1,<3, pytest + pytest-asyncio + respx + pytest-cov, ruff, mypy, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-08-26-vk-ai-cli-mcp-design.md` — читать вместе с планом. Все проверенные факты о VK API и MCP SDK живут там, в разделе 3. Не заменять их значениями по памяти.

## Global Constraints

Эти требования действуют в **каждой** задаче, повторять их в задачах не нужно.

- **Python:** `requires-python = ">=3.12"`; `.python-version` = `3.14`; CI-матрица 3.12 / 3.13 / 3.14.
- **VK API version:** `5.199`, единственная константа в `vk_ai/constants.py`, переопределяется через конфиг и `VK_API_VERSION`.
- **VK base URL:** `https://api.vk.com/method/` — единственный допустимый хост. Ни `method`, ни `params` не могут его изменить.
- **Токен VK:** передаётся только заголовком `Authorization: Bearer <token>`.
- **MCP SDK:** только v2 API (`from mcp.server import MCPServer`). Примеры из туториалов под v1 не применимы.
- **HTTP:** VK-клиент на `httpx` 0.28 (его мокает `respx`). `httpx2`, который тянет `mcp`, не трогаем.
- **Секреты:** токены только в `SecretStr`; никогда не попадают в stdout, логи, `repr`, traceback, сообщения об ошибках. Токен в argv не принимается ни одной командой.
- **stdout:** в режимах `json`/`jsonl`/`raw` в stdout идут только данные. Логи, предупреждения и диагностика — всегда в stderr. В MCP stdio stdout является транспортом — туда не пишем ничего.
- **Границы слоёв:** `services/` не импортирует `typer`, `rich`, `mcp`. `commands/` и `mcp_server/tools/` не обращаются к `VKClient` напрямую. Циклических импортов нет.
- **Типизация:** `mypy --strict` для `src/vk_ai`. `# type: ignore` только с кодом ошибки и комментарием-обоснованием.
- **Стиль:** `ruff` line-length 100, target py312. Отладочный вывод и `print()` в коммиты не попадают.
- **Тесты:** реальный VK API не вызывается никогда. Всё через `respx` или подменённый транспорт.
- **Коммиты:** subject ≤ 50 символов, imperative mood, английский, без `Co-Authored-By` и любых подписей. Каждая задача завершается коммитом. `git commit --amend` не используется.
- **Язык артефактов:** код, docstrings, README, `docs/`, CHANGELOG, сообщения об ошибках — английский.

---

## File Structure

Карта ответственности. Каждый файл делает одну вещь.

| Файл | Ответственность |
|---|---|
| `src/vk_ai/constants.py` | Константы: версия API, base URL, дефолты таймаутов и лимитов |
| `src/vk_ai/version.py` | `__version__` из метаданных пакета |
| `src/vk_ai/exceptions.py` | Иерархия исключений и их коды выхода |
| `src/vk_ai/redaction.py` | `redact()` — единственная реализация вычищения секретов |
| `src/vk_ai/config.py` | `Settings`, загрузка TOML, порядок приоритетов |
| `src/vk_ai/context.py` | `AppContext`, фабрика `VKClient` |
| `src/vk_ai/logging.py` | Настройка логирования в stderr + `RedactingFilter` |
| `src/vk_ai/output.py` | Рендер `table`/`json`/`jsonl`/`raw` и конверт ошибки |
| `src/vk_ai/api/params.py` | Сериализация параметров VK и парсер `key=value` |
| `src/vk_ai/api/client.py` | `VKClient`: запрос, разбор конверта, валидация имени метода |
| `src/vk_ai/api/errors.py` | Маппинг кодов VK на классы исключений + подсказки |
| `src/vk_ai/api/retry.py` | Политика повторов: что можно повторять и с какой задержкой |
| `src/vk_ai/api/pagination.py` | `paginate()` — асинхронный генератор по offset/count |
| `src/vk_ai/registry/models.py` | `MethodInfo`, `Access`, `TokenKind`, `ParamInfo` |
| `src/vk_ai/registry/methods.py` | Данные реестра методов |
| `src/vk_ai/registry/lookup.py` | Поиск и классификация методов |
| `src/vk_ai/auth/models.py` | `StoredCredentials` |
| `src/vk_ai/auth/storage.py` | `CredentialStore`: keyring, файл, env |
| `src/vk_ai/auth/oauth.py` | VK ID: PKCE, локальный redirect, обмен и refresh |
| `src/vk_ai/auth/direct.py` | Legacy password grant |
| `src/vk_ai/auth/manager.py` | Выдача актуального токена, авто-refresh |
| `src/vk_ai/services/*.py` | Бизнес-логика по областям VK + Pydantic-модели ответов |
| `src/vk_ai/commands/_common.py` | Общие опции, декоратор обработки ошибок, коды выхода |
| `src/vk_ai/commands/*.py` | Группы команд Typer |
| `src/vk_ai/cli.py` | Сборка приложения, глобальные опции, `main()` |
| `src/vk_ai/mcp_server/policy.py` | Enforcement read-only |
| `src/vk_ai/mcp_server/schemas.py` | Pydantic-модели результатов MCP-инструментов |
| `src/vk_ai/mcp_server/tools/*.py` | Регистрация инструментов |
| `src/vk_ai/mcp_server/server.py` | Сборка `MCPServer`, транспорты, безопасность |

---

### Task 1: Скаффолд проекта и tooling

**Files:**
- Create: `pyproject.toml`, `.python-version`, `.gitignore`, `src/vk_ai/__init__.py`, `src/vk_ai/version.py`, `src/vk_ai/constants.py`, `src/vk_ai/py.typed`
- Test: `tests/unit/test_version.py`

**Interfaces:**
- Consumes: ничего.
- Produces: `vk_ai.version.__version__: str`; `vk_ai.constants.VK_API_VERSION: str`, `VK_API_BASE_URL: str`, `DEFAULT_TIMEOUT: float`, `DEFAULT_RETRIES: int`, `DEFAULT_PAGE_SIZE: int`, `DEFAULT_MAX_ITEMS: int`, `MCP_DEFAULT_MAX_ITEMS: int`, `MCP_HARD_MAX_ITEMS: int`, `USER_AGENT: str`.

- [ ] **Step 1: Создать `pyproject.toml`**

```toml
[project]
name = "vk-ai-cli-mcp"
version = "0.1.0"
description = "VK (VKontakte) API command-line interface and MCP server for AI agents and automation"
readme = "README.md"
license = "MIT"
requires-python = ">=3.12"
authors = [{ name = "stufently" }]
keywords = [
    "vk", "vkontakte", "vk-api", "vkontakte-api", "vk-cli", "vkontakte-cli",
    "ai", "ai-cli", "mcp", "mcp-server", "model-context-protocol",
    "claude", "claude-code", "codex", "cursor", "ai-agent", "ai-agents", "automation",
]
classifiers = [
    "Development Status :: 4 - Beta",
    "Environment :: Console",
    "Intended Audience :: Developers",
    "License :: OSI Approved :: MIT License",
    "Programming Language :: Python :: 3.12",
    "Programming Language :: Python :: 3.13",
    "Programming Language :: Python :: 3.14",
    "Topic :: Internet",
    "Topic :: Software Development :: Libraries :: Python Modules",
    "Typing :: Typed",
]
dependencies = [
    "typer>=0.27,<1",
    "rich>=15,<16",
    "httpx>=0.28,<0.29",
    "pydantic>=2.12,<3",
    "platformdirs>=4.11,<5",
    "keyring>=25.7,<26",
    "mcp>=2.1,<3",
]

[project.scripts]
vk-ai = "vk_ai.cli:main"
vk-ai-cli-mcp = "vk_ai.cli:main"

[project.urls]
Homepage = "https://github.com/stufently/vk-ai-cli-mcp"
Repository = "https://github.com/stufently/vk-ai-cli-mcp"
Issues = "https://github.com/stufently/vk-ai-cli-mcp/issues"
Changelog = "https://github.com/stufently/vk-ai-cli-mcp/blob/main/CHANGELOG.md"

[dependency-groups]
dev = [
    "pytest>=9,<10",
    "pytest-asyncio>=1.4,<2",
    "pytest-cov>=7,<8",
    "respx>=0.23,<0.24",
    "ruff>=0.16,<0.17",
    "mypy>=2.3,<3",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/vk_ai"]

[tool.ruff]
line-length = 100
target-version = "py312"
src = ["src", "tests"]

[tool.ruff.lint]
select = ["E", "F", "I", "N", "UP", "B", "SIM", "RUF", "ANN", "S", "TID"]
ignore = ["ANN401"]

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101", "ANN", "S105", "S106"]

[tool.mypy]
python_version = "3.12"
strict = true
files = ["src/vk_ai"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
addopts = "-m 'not integration'"
markers = ["integration: hits the real VK API, requires VK_TOKEN, never runs in CI"]

[tool.coverage.report]
fail_under = 80
show_missing = true
```

- [ ] **Step 2: Создать `.python-version` и `.gitignore`**

`.python-version`:
```
3.14
```

`.gitignore`:
```
__pycache__/
*.py[cod]
.venv/
.mypy_cache/
.ruff_cache/
.pytest_cache/
.coverage
htmlcov/
dist/
build/
*.egg-info/
.env
credentials/
```

- [ ] **Step 3: Написать падающий тест на версию**

`tests/unit/test_version.py`:
```python
from vk_ai.version import __version__


def test_version_is_a_release_string() -> None:
    assert __version__
    assert __version__ != "0.0.0+unknown"
    assert __version__.count(".") >= 2
```

- [ ] **Step 4: Запустить тест — должен упасть**

Run: `uv run pytest tests/unit/test_version.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'vk_ai'`

- [ ] **Step 5: Создать пакет**

`src/vk_ai/__init__.py`:
```python
"""VK (VKontakte) API command-line interface and MCP server."""

from vk_ai.version import __version__

__all__ = ["__version__"]
```

`src/vk_ai/version.py`:
```python
"""Single source of the package version."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("vk-ai-cli-mcp")
except PackageNotFoundError:  # pragma: no cover - only when running from a raw checkout
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
```

`src/vk_ai/constants.py`:
```python
"""Project-wide constants.

VK_API_VERSION is verified against https://dev.vk.com/ru/reference/versions.
Do not change it from memory - check the source first.
"""

from vk_ai.version import __version__

VK_API_VERSION = "5.199"
VK_API_BASE_URL = "https://api.vk.com/method/"
VK_ID_AUTHORIZE_URL = "https://id.vk.ru/authorize"
VK_ID_TOKEN_URL = "https://id.vk.ru/oauth2/auth"
VK_ID_REVOKE_URL = "https://id.vk.ru/oauth2/revoke"
VK_OAUTH_DIRECT_URL = "https://oauth.vk.com/token"

USER_AGENT = f"vk-ai-cli-mcp/{__version__}"

DEFAULT_TIMEOUT = 20.0
DEFAULT_RETRIES = 3
DEFAULT_PAGE_SIZE = 100
DEFAULT_MAX_ITEMS = 1000
DEFAULT_REDIRECT_PORT = 8767

MCP_DEFAULT_MAX_ITEMS = 50
MCP_HARD_MAX_ITEMS = 200

APP_NAME = "vk-ai-cli-mcp"
```

Создать пустой `src/vk_ai/py.typed` (маркер PEP 561).

- [ ] **Step 6: Установить окружение и прогнать тест**

Run:
```bash
uv sync --all-extras --dev
uv run pytest tests/unit/test_version.py -v
```
Expected: PASS

- [ ] **Step 7: Проверить линтеры на пустом проекте**

Run: `uv run ruff check . && uv run ruff format --check . && uv run mypy src`
Expected: всё чисто. Если `ruff format --check` ругается — выполнить `uv run ruff format .` и закоммитить результат.

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml uv.lock .python-version .gitignore src tests
git commit -m "Scaffold project with uv and tooling"
```

---

### Task 2: Исключения и redaction

**Files:**
- Create: `src/vk_ai/exceptions.py`, `src/vk_ai/redaction.py`
- Test: `tests/unit/test_redaction.py`, `tests/unit/test_exceptions.py`

**Interfaces:**
- Consumes: ничего.
- Produces: `redact(value: Any) -> Any`; `REDACTED: str = "***"`; классы `VKAIError`, `ConfigurationError`, `AuthenticationError`, `NetworkError`, `TimeoutError`, `VKAPIError`, `VKPermissionError`, `VKAuthError`, `VKRateLimitError`, `VKCaptchaError`, `VKValidationError`, `VKNotFoundError`, `MalformedResponseError`, `MCPPolicyError`; у каждого атрибут `exit_code: int` и `error_type: str`.

- [ ] **Step 1: Написать падающие тесты redaction**

`tests/unit/test_redaction.py`:
```python
from vk_ai.redaction import REDACTED, redact

TOKEN = "vk1.a." + "z" * 60


def test_redacts_secret_keys() -> None:
    assert redact({"access_token": TOKEN}) == {"access_token": REDACTED}
    assert redact({"Refresh_Token": "x"}) == {"Refresh_Token": REDACTED}
    assert redact({"client_secret": "x"}) == {"client_secret": REDACTED}
    assert redact({"code_verifier": "x"}) == {"code_verifier": REDACTED}


def test_keeps_error_code_and_generic_key() -> None:
    # `code` is VK's error_code - redacting it would break every error message.
    assert redact({"error_code": 7, "code": 7}) == {"error_code": 7, "code": 7}
    assert redact({"keyboard": "visible"}) == {"keyboard": "visible"}


def test_redacts_token_shaped_values_anywhere() -> None:
    assert redact({"note": TOKEN}) == {"note": REDACTED}
    assert redact(["a", TOKEN]) == ["a", REDACTED]
    assert redact("prefix " + TOKEN + " suffix") == REDACTED


def test_recurses_into_nested_structures() -> None:
    payload = {"outer": {"inner": [{"access_token": TOKEN}]}}
    assert redact(payload) == {"outer": {"inner": [{"access_token": REDACTED}]}}


def test_depth_is_bounded() -> None:
    deep: dict[str, object] = {"k": "v"}
    for _ in range(50):
        deep = {"k": deep}
    redact(deep)  # must return, not blow the stack


def test_leaves_plain_data_untouched() -> None:
    assert redact({"user_ids": [1, 2], "count": 20}) == {"user_ids": [1, 2], "count": 20}
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_redaction.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'vk_ai.redaction'`

- [ ] **Step 3: Реализовать `redaction.py`**

```python
"""Secret scrubbing. The single implementation used by logging, errors and output."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "***"
_MAX_DEPTH = 12

# Full names on purpose: bare `code` is VK's error_code and bare `key` appears in
# harmless fields such as `keyboard`. Redacting either would corrupt error output.
_SECRET_KEYS = frozenset(
    {
        "access_token",
        "refresh_token",
        "id_token",
        "token",
        "client_secret",
        "secret",
        "password",
        "authorization",
        "code_verifier",
        "code_challenge",
        "captcha_key",
        "api_key",
        "sig",
    }
)

_TOKEN_PATTERNS = (
    re.compile(r"vk1\.a\.[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b[0-9a-f]{40,}\b"),
)


def _is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(secret in lowered for secret in _SECRET_KEYS)


def _redact_str(value: str) -> str:
    return REDACTED if any(p.search(value) for p in _TOKEN_PATTERNS) else value


def redact(value: Any, _depth: int = 0) -> Any:
    """Return `value` with every secret replaced by `REDACTED`."""
    if _depth >= _MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return _redact_str(value)
    if isinstance(value, dict):
        return {
            key: REDACTED if isinstance(key, str) and _is_secret_key(key) else redact(item, _depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return type(value)(redact(item, _depth + 1) for item in value)
    return value
```

- [ ] **Step 4: Прогнать тесты redaction**

Run: `uv run pytest tests/unit/test_redaction.py -v`
Expected: PASS (все 6)

- [ ] **Step 5: Написать падающие тесты исключений**

`tests/unit/test_exceptions.py`:
```python
import pytest

from vk_ai.exceptions import (
    AuthenticationError,
    MCPPolicyError,
    NetworkError,
    VKAPIError,
    VKPermissionError,
    VKRateLimitError,
)

TOKEN = "vk1.a." + "q" * 60


def test_exit_codes_are_stable() -> None:
    assert AuthenticationError("x").exit_code == 3
    assert VKAPIError("x", code=1, method="users.get").exit_code == 4
    assert NetworkError("x").exit_code == 5
    assert MCPPolicyError("x").exit_code == 6


def test_error_type_is_snake_case() -> None:
    assert VKPermissionError("x", code=7, method="wall.post").error_type == "vk_permission_error"
    assert VKRateLimitError("x", code=6, method="users.get").error_type == "vk_rate_limit_error"


def test_vk_api_error_carries_context() -> None:
    err = VKAPIError("denied", code=7, method="wall.post", params={"owner_id": -1})
    assert err.code == 7
    assert err.method == "wall.post"
    assert err.params == {"owner_id": -1}


def test_token_never_leaks_through_the_exception() -> None:
    err = VKAPIError("bad", code=5, method="users.get", params={"access_token": TOKEN})
    for rendered in (str(err), repr(err), str(err.params)):
        assert TOKEN not in rendered

    with pytest.raises(VKAPIError) as excinfo:
        raise err
    assert TOKEN not in repr(excinfo.value)
```

- [ ] **Step 6: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_exceptions.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'vk_ai.exceptions'`

- [ ] **Step 7: Реализовать `exceptions.py`**

```python
"""Exception hierarchy. Every exception knows its CLI exit code and machine-readable type."""

from __future__ import annotations

import re
from typing import Any

from vk_ai.redaction import redact

_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


class VKAIError(Exception):
    """Base class for everything this package raises."""

    exit_code = 1

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    @property
    def error_type(self) -> str:
        return _CAMEL_BOUNDARY.sub("_", type(self).__name__).lower()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": self.error_type, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        return payload


class ConfigurationError(VKAIError):
    exit_code = 3


class AuthenticationError(VKAIError):
    exit_code = 3


class NetworkError(VKAIError):
    exit_code = 5

    def __init__(self, message: str, *, status_code: int | None = None, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        self.status_code = status_code

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        return payload


class TimeoutError(NetworkError):  # noqa: A001 - deliberately shadows the builtin inside this package
    pass


class VKAPIError(VKAIError):
    exit_code = 4

    def __init__(
        self,
        message: str,
        *,
        code: int,
        method: str,
        params: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, hint=hint)
        self.code = code
        self.method = method
        self.params: dict[str, Any] = redact(dict(params or {}))
        self.extra: dict[str, Any] = redact(dict(extra or {}))

    def __repr__(self) -> str:
        return f"{type(self).__name__}(code={self.code!r}, method={self.method!r})"

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        payload["code"] = self.code
        payload["method"] = self.method
        if self.extra:
            payload.update(self.extra)
        return payload


class VKPermissionError(VKAPIError):
    pass


class VKAuthError(VKAPIError):
    pass


class VKRateLimitError(VKAPIError):
    pass


class VKCaptchaError(VKAPIError):
    pass


class VKValidationError(VKAPIError):
    pass


class VKNotFoundError(VKAPIError):
    pass


class MalformedResponseError(VKAPIError):
    pass


class MCPPolicyError(VKAIError):
    exit_code = 6
```

- [ ] **Step 8: Прогнать оба набора тестов и линтеры**

Run: `uv run pytest tests/unit/test_redaction.py tests/unit/test_exceptions.py -v && uv run ruff check . && uv run mypy src`
Expected: PASS, чисто

- [ ] **Step 9: Commit**

```bash
git add src/vk_ai/exceptions.py src/vk_ai/redaction.py tests/unit
git commit -m "Add exception hierarchy and secret redaction"
```

---

### Task 3: Конфигурация и порядок приоритетов

**Files:**
- Create: `src/vk_ai/config.py`
- Test: `tests/unit/test_config.py`

**Interfaces:**
- Consumes: `vk_ai.constants`, `vk_ai.exceptions.ConfigurationError`.
- Produces: `Settings` (frozen Pydantic-модель) с полями `profile: str`, `api_version: str`, `timeout: float`, `retries: int`, `output: OutputMode`, `lang: str | None`, `client_id: str | None`, `redirect_port: int`, `max_items: int`, `mcp_read_only: bool`, `mcp_max_items: int`; `OutputMode` (`StrEnum`: `TABLE`, `JSON`, `JSONL`, `RAW`); `load_settings(*, cli: Mapping[str, Any] | None = None, env: Mapping[str, str] | None = None, config_path: Path | None = None) -> Settings`; `default_config_path() -> Path`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_config.py`:
```python
from pathlib import Path

import pytest

from vk_ai.config import OutputMode, Settings, load_settings
from vk_ai.exceptions import ConfigurationError

CONFIG = """
profile = "work"

[defaults]
api_version = "5.199"
timeout = 30.0
output = "json"

[profiles.work]
timeout = 45.0
client_id = "51234567"
"""


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(CONFIG)
    return path


def test_builtin_defaults_when_nothing_is_configured(tmp_path: Path) -> None:
    settings = load_settings(cli={}, env={}, config_path=tmp_path / "missing.toml")
    assert settings.profile == "default"
    assert settings.api_version == "5.199"
    assert settings.output is OutputMode.TABLE
    assert settings.timeout == 20.0


def test_config_file_overrides_builtin_defaults(config_file: Path) -> None:
    settings = load_settings(cli={}, env={}, config_path=config_file)
    assert settings.profile == "work"
    assert settings.output is OutputMode.JSON


def test_profile_section_overrides_global_defaults(config_file: Path) -> None:
    settings = load_settings(cli={}, env={}, config_path=config_file)
    assert settings.timeout == 45.0  # profiles.work wins over defaults
    assert settings.client_id == "51234567"


def test_env_overrides_config(config_file: Path) -> None:
    settings = load_settings(cli={}, env={"VK_AI_TIMEOUT": "5"}, config_path=config_file)
    assert settings.timeout == 5.0


def test_cli_overrides_everything(config_file: Path) -> None:
    settings = load_settings(
        cli={"timeout": 1.5, "output": "jsonl"},
        env={"VK_AI_TIMEOUT": "5", "VK_AI_OUTPUT": "raw"},
        config_path=config_file,
    )
    assert settings.timeout == 1.5
    assert settings.output is OutputMode.JSONL


def test_profile_selection_precedence(config_file: Path) -> None:
    assert load_settings(cli={}, env={}, config_path=config_file).profile == "work"
    assert load_settings(cli={}, env={"VK_AI_PROFILE": "p2"}, config_path=config_file).profile == "p2"
    assert load_settings(cli={"profile": "p3"}, env={"VK_AI_PROFILE": "p2"}, config_path=config_file).profile == "p3"


def test_broken_config_reports_configuration_error(tmp_path: Path) -> None:
    bad = tmp_path / "config.toml"
    bad.write_text("this is not = = toml")
    with pytest.raises(ConfigurationError):
        load_settings(cli={}, env={}, config_path=bad)


def test_settings_are_immutable(tmp_path: Path) -> None:
    settings = load_settings(cli={}, env={}, config_path=tmp_path / "none.toml")
    with pytest.raises(Exception):
        settings.timeout = 99.0  # type: ignore[misc]


def test_no_secret_fields_on_settings() -> None:
    assert "token" not in " ".join(Settings.model_fields)
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_config.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'vk_ai.config'`

- [ ] **Step 3: Реализовать `config.py`**

Требования к реализации:
- Читать TOML через `tomllib` (stdlib).
- Слои сливать строго в порядке: builtin → `[defaults]` → `[defaults.mcp]` → `[profiles.<active>]` → env → cli. Каждый следующий слой перекрывает предыдущий **только по заданным ключам** (`None` в cli-словаре значит «не задано» и не перекрывает).
- Профиль выбирается до слияния: `cli["profile"]` → `env["VK_AI_PROFILE"]` → `config["profile"]` → `"default"`.
- Карта env-имён: `VK_API_VERSION`→`api_version`, `VK_AI_TIMEOUT`→`timeout`, `VK_AI_RETRIES`→`retries`, `VK_AI_OUTPUT`→`output`, `VK_AI_PROFILE`→`profile`.
- Любая ошибка разбора TOML, неизвестный `output` или отрицательный `timeout` → `ConfigurationError` с внятным текстом.
- `Settings.model_config = ConfigDict(frozen=True, extra="forbid")`.
- `default_config_path()` = `Path(platformdirs.user_config_dir(APP_NAME)) / "config.toml"`, переопределяется `VK_AI_CONFIG`.
- Поля токена в `Settings` нет и появиться не должно.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_config.py -v`
Expected: PASS (9 тестов)

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/config.py tests/unit/test_config.py
git commit -m "Add settings with documented precedence"
```

---

### Task 4: Сериализация и парсинг параметров

**Files:**
- Create: `src/vk_ai/api/__init__.py`, `src/vk_ai/api/params.py`
- Test: `tests/unit/test_params.py`

**Interfaces:**
- Consumes: ничего из проекта.
- Produces: `encode_params(params: Mapping[str, Any]) -> dict[str, str]`; `parse_kv(pairs: Sequence[str]) -> dict[str, Any]`; `parse_scalar(raw: str) -> Any`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_params.py`:
```python
import pytest

from vk_ai.api.params import encode_params, parse_kv, parse_scalar


def test_encode_scalars() -> None:
    assert encode_params({"count": 20, "ratio": 1.5, "q": "hi"}) == {
        "count": "20",
        "ratio": "1.5",
        "q": "hi",
    }


def test_encode_booleans_as_one_and_zero() -> None:
    assert encode_params({"extended": True, "hidden": False}) == {"extended": "1", "hidden": "0"}


def test_encode_drops_none() -> None:
    assert encode_params({"q": "x", "fields": None}) == {"q": "x"}


def test_encode_sequences_as_comma_separated() -> None:
    assert encode_params({"user_ids": [1, 2, 3]}) == {"user_ids": "1,2,3"}
    assert encode_params({"fields": ("photo_200", "city")}) == {"fields": "photo_200,city"}


def test_encode_dict_as_compact_json() -> None:
    assert encode_params({"filters": {"a": 1}}) == {"filters": '{"a":1}'}


def test_encode_rejects_unsupported_types() -> None:
    with pytest.raises(TypeError):
        encode_params({"when": object()})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("true", True),
        ("TRUE", True),
        ("false", False),
        ("null", None),
        ("none", None),
        ("42", 42),
        ("-7", -7),
        ("1.5", 1.5),
        ("[1,2]", [1, 2]),
        ('{"a":1}', {"a": 1}),
        ("hello", "hello"),
        ("007", 7),
        ("1,2", "1,2"),
        ("[broken", "[broken"),
        ("", ""),
    ],
)
def test_parse_scalar(raw: str, expected: object) -> None:
    assert parse_scalar(raw) == expected


def test_parse_kv_splits_on_first_equals_only() -> None:
    assert parse_kv(["message=a=b"]) == {"message": "a=b"}


def test_parse_kv_repeated_key_becomes_list() -> None:
    assert parse_kv(["id=1", "id=2"]) == {"id": [1, 2]}


def test_parse_kv_rejects_pair_without_equals() -> None:
    with pytest.raises(ValueError, match="expected key=value"):
        parse_kv(["oops"])


def test_parse_never_evaluates_python() -> None:
    assert parse_scalar("__import__('os').system('true')") == "__import__('os').system('true')"
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_params.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `params.py`**

Правила разбора `parse_scalar`, строго по порядку: `true`/`false` (регистронезависимо) → bool; `null`/`none` → `None`; `^-?\d+$` → `int`; `^-?\d+\.\d+$` → `float`; строка начинается с `[` или `{` → попытка `json.loads`, при `JSONDecodeError` вернуть исходную строку; иначе строка. **`eval` и `ast.literal_eval` не используются ни в каком виде.**

`encode_params` по типам: `bool`→`"1"`/`"0"` (проверять **до** `int`, потому что `bool` — подкласс `int`); `None`→ключ выбрасывается; `list`/`tuple`/`set`→элементы через запятую (каждый через ту же скалярную кодировку); `dict`→`json.dumps(..., separators=(",", ":"), ensure_ascii=False)`; `int`/`float`→`str()`; `str`→как есть; иначе `TypeError`.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_params.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/api tests/unit/test_params.py
git commit -m "Add VK parameter encoding and kv parser"
```

---

### Task 5: Реестр методов VK

**Files:**
- Create: `src/vk_ai/registry/__init__.py`, `src/vk_ai/registry/models.py`, `src/vk_ai/registry/methods.py`, `src/vk_ai/registry/lookup.py`
- Test: `tests/unit/test_registry.py`

**Interfaces:**
- Consumes: ничего из проекта.
- Produces: `Access` (`StrEnum`: `READ`, `WRITE`, `DESTRUCTIVE`); `TokenKind` (`StrEnum`: `USER`, `COMMUNITY`, `SERVICE`, `UNKNOWN`); `ParamInfo`; `MethodInfo`; `METHODS: Mapping[str, MethodInfo]`; `lookup(name: str) -> MethodInfo | None`; `is_read_only(name: str) -> bool` (неизвестный метод → `False`); `search(query: str, limit: int = 20) -> list[MethodInfo]`; `permission_hint(name: str) -> str | None`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_registry.py`:
```python
from vk_ai.registry.lookup import is_read_only, lookup, permission_hint, search
from vk_ai.registry.methods import METHODS
from vk_ai.registry.models import Access, TokenKind


def test_registry_covers_the_documented_areas() -> None:
    areas = {name.split(".")[0] for name in METHODS}
    assert {"users", "friends", "groups", "wall", "messages", "photos", "video", "utils"} <= areas
    assert len(METHODS) >= 60


def test_every_entry_is_complete() -> None:
    for name, info in METHODS.items():
        assert info.name == name
        assert "." in name
        assert info.summary and info.summary[0].isupper()
        assert info.token_kinds
        assert info.verified_on is not None


def test_known_read_and_write_classification() -> None:
    assert lookup("users.get").access is Access.READ
    assert lookup("wall.post").access is Access.WRITE
    assert lookup("wall.delete").access is Access.DESTRUCTIVE
    assert lookup("messages.send").access is Access.WRITE


def test_unknown_method_is_never_read_only() -> None:
    assert lookup("totally.unknown") is None
    assert is_read_only("totally.unknown") is False
    # A get-shaped name must not sneak through on heuristics alone.
    assert is_read_only("mystery.getSomething") is False


def test_messages_are_marked_community_token_only() -> None:
    info = lookup("messages.send")
    assert info is not None
    assert TokenKind.COMMUNITY in info.token_kinds
    assert info.note is not None and "community" in info.note.lower()


def test_video_search_records_the_special_permission() -> None:
    info = lookup("video.search")
    assert info is not None
    assert info.note is not None and "devsupport" in info.note.lower()


def test_permission_hint_mentions_token_kind() -> None:
    hint = permission_hint("users.search")
    assert hint is not None
    assert "user" in hint.lower()


def test_search_finds_by_substring() -> None:
    names = {m.name for m in search("wall")}
    assert "wall.get" in names
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_registry.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `models.py` и `lookup.py`**

`MethodInfo` — Pydantic-модель, `frozen=True`, поля: `name: str`, `access: Access`, `token_kinds: frozenset[TokenKind]`, `scope: str | None = None`, `summary: str`, `params: tuple[ParamInfo, ...] = ()`, `note: str | None = None`, `verified_on: date`.

`ParamInfo`: `name: str`, `type: str`, `required: bool = False`, `description: str = ""`.

`lookup.py`:
- `lookup(name)` → `METHODS.get(name)`.
- `is_read_only(name)` → `(info := lookup(name)) is not None and info.access is Access.READ`. Никаких эвристик по префиксу.
- `search(query, limit)` — подстрока без учёта регистра по `name` и `summary`, сортировка по `name`.
- `permission_hint(name)` — строка вида `requires a user access token with scope 'wall'`, собранная из `token_kinds` и `scope`; при наличии `note` дописывает его.

- [ ] **Step 4: Наполнить `methods.py`**

Порядок работы, обязательный к соблюдению:
1. Скачать офлайн-копию `https://github.com/VKCOM/vk-api-schema` (последний push — апрель 2025, поэтому источник считается **устаревшим ориентиром**, а не истиной).
2. Для каждой записи открыть `https://dev.vk.com/ru/method/<method>` и списать оттуда: какие типы токена принимает метод и какой scope требует. Проставить `verified_on = date(2026, 8, 26)`.
3. **Ни один метод и ни один параметр не выдумывается.** Не нашёл подтверждения — не добавляй запись.

Минимальный обязательный набор (можно расширять): `users.get`, `users.search`, `users.getFollowers`, `friends.get`, `friends.getMutual`, `friends.areFriends`, `groups.get`, `groups.getById`, `groups.search`, `groups.getMembers`, `groups.isMember`, `wall.get`, `wall.getById`, `wall.search`, `wall.getComments`, `wall.post`, `wall.delete`, `wall.edit`, `messages.getConversations`, `messages.getHistory`, `messages.getById`, `messages.send`, `messages.delete`, `photos.getAlbums`, `photos.get`, `photos.getById`, `photos.getAll`, `video.get`, `video.search`, `utils.resolveScreenName`, `utils.getServerTime`, `utils.getShortLink`, `account.getInfo`, `account.getAppPermissions`, `board.getTopics`, `board.getComments`, `likes.getList`, `likes.isLiked`, `likes.add`, `likes.delete`, `market.get`, `market.getById`, `market.search`, `docs.get`, `docs.getById`, `status.get`, `newsfeed.search`, `stats.get`. Довести общее число до 60+.

Обязательные `note` (списаны с dev.vk.com, см. раздел 3.2 спеки):
- все `messages.*`: `"User tokens are no longer granted the 'messages' scope for new applications; use a community access token."`
- `video.search`, `video.get`: `"Requires the 'video' scope, granted only case by case via devsupport@corp.vk.com."`
- `users.search`, `groups.search`: `"User access token only; a service token is not accepted."`

- [ ] **Step 5: Прогнать тесты**

Run: `uv run pytest tests/unit/test_registry.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/vk_ai/registry tests/unit/test_registry.py
git commit -m "Add curated VK method registry"
```

---

### Task 6: VKClient — ядро запросов

**Files:**
- Create: `src/vk_ai/api/client.py`
- Test: `tests/unit/test_client.py`

**Interfaces:**
- Consumes: `constants`, `exceptions`, `api.params.encode_params`.
- Produces: `VKClient` с `__init__(token_provider, *, api_version, timeout, retries, lang, transport)`, `async __aenter__/__aexit__`, `async call(method, params=None) -> Any`, `async call_raw(method, params=None) -> dict[str, Any]`, свойство `is_closed: bool` (проксирует состояние внутреннего `httpx.AsyncClient` — на него опирается Task 15); `validate_method_name(name: str) -> str`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_client.py`:
```python
import httpx
import pytest
import respx

from vk_ai.api.client import VKClient, validate_method_name
from vk_ai.exceptions import MalformedResponseError, NetworkError, VKAPIError

TOKEN = "vk1.a." + "t" * 60


async def token_provider() -> str:
    return TOKEN


def make_client(**kwargs: object) -> VKClient:
    return VKClient(token_provider, retries=0, **kwargs)  # type: ignore[arg-type]


@respx.mock
async def test_successful_call_returns_response_field() -> None:
    route = respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 1, "first_name": "Pavel"}]})
    )
    async with make_client() as client:
        result = await client.call("users.get", {"user_ids": [1]})
    assert result == [{"id": 1, "first_name": "Pavel"}]
    assert route.called


@respx.mock
async def test_request_shape_is_correct() -> None:
    route = respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": []})
    )
    async with make_client() as client:
        await client.call("users.get", {"user_ids": [1, 2], "extended": True, "skip": None})

    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["User-Agent"].startswith("vk-ai-cli-mcp/")
    body = dict(httpx.QueryParams(request.content.decode()))
    assert body["user_ids"] == "1,2"
    assert body["extended"] == "1"
    assert body["v"] == "5.199"
    assert "skip" not in body


@respx.mock
async def test_call_raw_returns_the_whole_envelope() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [], "extra": 1})
    )
    async with make_client() as client:
        assert await client.call_raw("users.get") == {"response": [], "extra": 1}


@respx.mock
async def test_vk_error_becomes_an_exception() -> None:
    respx.post("https://api.vk.com/method/wall.post").mock(
        return_value=httpx.Response(
            200,
            json={"error": {"error_code": 7, "error_msg": "Permission to perform this action is denied"}},
        )
    )
    async with make_client() as client:
        with pytest.raises(VKAPIError) as excinfo:
            await client.call("wall.post", {"owner_id": -1})
    assert excinfo.value.code == 7
    assert excinfo.value.method == "wall.post"


@respx.mock
async def test_http_error_becomes_network_error() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(return_value=httpx.Response(503))
    async with make_client() as client:
        with pytest.raises(NetworkError) as excinfo:
            await client.call("users.get")
    assert excinfo.value.status_code == 503


@respx.mock
async def test_timeout_becomes_network_error() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(side_effect=httpx.ConnectTimeout("slow"))
    async with make_client() as client:
        with pytest.raises(NetworkError):
            await client.call("users.get")


@respx.mock
async def test_malformed_json_is_reported_safely() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, text="<html>gateway</html>" + TOKEN)
    )
    async with make_client() as client:
        with pytest.raises(MalformedResponseError) as excinfo:
            await client.call("users.get")
    assert TOKEN not in str(excinfo.value)


@respx.mock
async def test_envelope_without_response_or_error_is_malformed() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"unexpected": 1})
    )
    async with make_client() as client:
        with pytest.raises(MalformedResponseError):
            await client.call("users.get")


@pytest.mark.parametrize(
    "bad",
    ["", "users", "users.", ".get", "../secret", "https://evil.example/x", "users.get/../..", "users get"],
)
def test_method_name_validation_blocks_url_escapes(bad: str) -> None:
    with pytest.raises(ValueError):
        validate_method_name(bad)


def test_method_name_validation_accepts_real_names() -> None:
    assert validate_method_name("users.get") == "users.get"
    assert validate_method_name("messages.getConversations") == "messages.getConversations"


@respx.mock
async def test_url_is_always_on_the_official_host() -> None:
    route = respx.post("https://api.vk.com/method/utils.getServerTime").mock(
        return_value=httpx.Response(200, json={"response": 1})
    )
    async with make_client() as client:
        await client.call("utils.getServerTime")
    assert str(route.calls.last.request.url).startswith("https://api.vk.com/method/")
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_client.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `client.py`**

Ключевые требования:
- `validate_method_name` — regex `^[a-zA-Z][a-zA-Z0-9]*\.[a-zA-Z][a-zA-Z0-9]*$`, иначе `ValueError`. Вызывается **до** сборки URL.
- URL: `VK_API_BASE_URL + validated_name`. Никакой конкатенации пользовательского ввода в хост или путь помимо этого.
- `httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=min(timeout, 10.0)), limits=httpx.Limits(max_connections=10, max_keepalive_connections=5), follow_redirects=False, transport=transport)`.
- Запрос: `POST`, `data=encode_params({**params, "v": api_version, "lang": lang})`, заголовки `Authorization`, `User-Agent`, `Accept: application/json`.
- Порядок разбора: HTTP-статус вне 2xx → `NetworkError(status_code=…)`; `httpx.TransportError` → `NetworkError` (для таймаутов — `TimeoutError`); `response.json()` бросил → `MalformedResponseError` с телом, обрезанным до 200 символов и пропущенным через `redact()`; ключ `error` → делегировать в `errors.build_error()` (Task 7; до неё — временно `VKAPIError`); ключ `response` → вернуть; иначе `MalformedResponseError`.
- `__aexit__` обязательно закрывает `AsyncClient`.
- Повторов на этом шаге ещё нет — `retries` принимается, но не используется до Task 8.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_client.py -v`
Expected: PASS (12 тестов)

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/api/client.py tests/unit/test_client.py
git commit -m "Add async VK API client core"
```

---

### Task 7: Маппинг ошибок VK

**Files:**
- Create: `src/vk_ai/api/errors.py`
- Modify: `src/vk_ai/api/client.py` — заменить временное построение ошибки на `build_error()`
- Test: `tests/unit/test_api_errors.py`

**Interfaces:**
- Consumes: `exceptions`, `registry.lookup.permission_hint`.
- Produces: `build_error(payload: Mapping[str, Any], *, method: str, params: Mapping[str, Any]) -> VKAPIError`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_api_errors.py`:
```python
import pytest

from vk_ai.api.errors import build_error
from vk_ai.exceptions import (
    VKAPIError,
    VKAuthError,
    VKCaptchaError,
    VKNotFoundError,
    VKPermissionError,
    VKRateLimitError,
    VKValidationError,
)


def err(code: int, **extra: object) -> dict[str, object]:
    return {"error_code": code, "error_msg": f"message {code}", **extra}


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (5, VKAuthError),
        (27, VKAuthError),
        (28, VKAuthError),
        (6, VKRateLimitError),
        (9, VKRateLimitError),
        (29, VKRateLimitError),
        (7, VKPermissionError),
        (15, VKPermissionError),
        (30, VKPermissionError),
        (203, VKPermissionError),
        (14, VKCaptchaError),
        (17, VKValidationError),
        (18, VKNotFoundError),
        (113, VKNotFoundError),
        (10, VKAPIError),
        (1, VKAPIError),
    ],
)
def test_code_maps_to_class(code: int, expected: type[VKAPIError]) -> None:
    error = build_error(err(code), method="users.get", params={})
    assert type(error) is expected
    assert error.code == code


def test_captcha_carries_sid_and_image_but_no_bypass() -> None:
    error = build_error(
        err(14, captcha_sid="123", captcha_img="https://api.vk.com/captcha.php?sid=123"),
        method="messages.send",
        params={},
    )
    assert isinstance(error, VKCaptchaError)
    assert error.extra["captcha_sid"] == "123"
    assert "captcha_img" in error.extra


def test_validation_carries_redirect_uri() -> None:
    error = build_error(err(17, redirect_uri="https://m.vk.com/login?act=security_check"), method="users.get", params={})
    assert isinstance(error, VKValidationError)
    assert "redirect_uri" in error.extra


def test_permission_error_gets_a_registry_hint() -> None:
    error = build_error(err(7), method="messages.send", params={})
    assert error.hint is not None
    assert "community" in error.hint.lower()


def test_request_params_from_vk_are_redacted() -> None:
    token = "vk1.a." + "s" * 60
    error = build_error(
        {"error_code": 5, "error_msg": "auth failed",
         "request_params": [{"key": "access_token", "value": token}]},
        method="users.get",
        params={"access_token": token},
    )
    assert token not in repr(error)
    assert token not in str(error.to_dict())
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_api_errors.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `errors.py`**

Таблица кодов (значения сверены с https://dev.vk.com/ru/reference/errors):

```python
_ERROR_CLASSES: dict[int, type[VKAPIError]] = {
    5: VKAuthError, 27: VKAuthError, 28: VKAuthError,
    6: VKRateLimitError, 9: VKRateLimitError, 29: VKRateLimitError,
    7: VKPermissionError, 15: VKPermissionError, 30: VKPermissionError,
    200: VKPermissionError, 201: VKPermissionError, 203: VKPermissionError,
    14: VKCaptchaError,
    17: VKValidationError, 24: VKValidationError,
    18: VKNotFoundError, 100: VKNotFoundError, 101: VKNotFoundError, 113: VKNotFoundError,
}
```

`build_error`:
- Класс = `_ERROR_CLASSES.get(code, VKAPIError)`.
- `extra` собирается из безопасных полей ответа: `captcha_sid`, `captcha_img`, `redirect_uri`, `error_subcode`, `request_params` (последний прогоняется через `redact()` конструктором `VKAPIError`).
- Для `VKPermissionError` и `VKAuthError` подставляется `hint = permission_hint(method)`.
- **`captcha_key` в ответ не подставляется и captcha не решается.** Пользователю показываются только `captcha_sid` и `captcha_img`.

- [ ] **Step 4: Подключить в клиенте и прогнать всё**

Run: `uv run pytest tests/unit/test_api_errors.py tests/unit/test_client.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/api/errors.py src/vk_ai/api/client.py tests/unit/test_api_errors.py
git commit -m "Map VK error codes to typed exceptions"
```

---

### Task 8: Политика повторов

**Files:**
- Create: `src/vk_ai/api/retry.py`
- Modify: `src/vk_ai/api/client.py` — обернуть запрос в цикл повторов
- Test: `tests/unit/test_retry.py`

**Interfaces:**
- Consumes: `exceptions`, `registry.lookup.lookup`, `registry.models.Access`.
- Produces: `is_retryable(error: Exception) -> bool`; `method_allows_retry(method: str) -> bool`; `backoff_delay(attempt: int, *, base: float = 0.5, max_delay: float = 8.0, rng: Random | None = None) -> float`; `RetryPolicy` (dataclass: `retries: int`, `base: float`, `max_delay: float`).

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_retry.py`:
```python
import random

import httpx
import pytest
import respx

from vk_ai.api.client import VKClient
from vk_ai.api.retry import backoff_delay, is_retryable, method_allows_retry
from vk_ai.exceptions import NetworkError, VKAPIError, VKCaptchaError, VKPermissionError, VKRateLimitError

TOKEN = "vk1.a." + "r" * 60


async def token_provider() -> str:
    return TOKEN


def vk(code: int) -> VKAPIError:
    return VKAPIError("x", code=code, method="users.get")


def test_retryable_errors() -> None:
    assert is_retryable(NetworkError("boom", status_code=503))
    assert is_retryable(NetworkError("boom", status_code=429))
    assert is_retryable(vk(1))
    assert is_retryable(vk(6))
    assert is_retryable(vk(10))


def test_never_retryable_errors() -> None:
    assert not is_retryable(VKPermissionError("x", code=7, method="wall.post"))
    assert not is_retryable(VKCaptchaError("x", code=14, method="messages.send"))
    assert not is_retryable(vk(5))
    assert not is_retryable(vk(9))
    assert not is_retryable(vk(15))
    assert not is_retryable(vk(17))
    assert not is_retryable(VKRateLimitError("x", code=29, method="users.get"))
    assert not is_retryable(NetworkError("bad request", status_code=400))


def test_read_methods_may_retry() -> None:
    assert method_allows_retry("users.get") is True
    assert method_allows_retry("wall.get") is True


def test_write_methods_may_not_retry() -> None:
    assert method_allows_retry("wall.post") is False
    assert method_allows_retry("wall.delete") is False


def test_messages_send_is_the_only_retryable_write() -> None:
    # VK deduplicates by random_id, so replaying the same request is safe.
    assert method_allows_retry("messages.send") is True


def test_unknown_method_may_not_retry() -> None:
    assert method_allows_retry("mystery.doThing") is False


def test_backoff_grows_and_is_jittered() -> None:
    rng = random.Random(0)
    delays = [backoff_delay(attempt, rng=rng) for attempt in range(5)]
    assert all(0 < d <= 8.0 for d in delays)
    assert delays[3] > delays[0]
    assert backoff_delay(0, rng=random.Random(1)) != backoff_delay(0, rng=random.Random(2))


@respx.mock
async def test_client_retries_a_read_method(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vk_ai.api.client.asyncio.sleep", lambda _: None)
    route = respx.post("https://api.vk.com/method/users.get").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"response": [1]})]
    )
    async with VKClient(token_provider, retries=2) as client:
        assert await client.call("users.get") == [1]
    assert route.call_count == 2


@respx.mock
async def test_client_does_not_retry_a_write_method(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vk_ai.api.client.asyncio.sleep", lambda _: None)
    route = respx.post("https://api.vk.com/method/wall.post").mock(return_value=httpx.Response(503))
    async with VKClient(token_provider, retries=3) as client:
        with pytest.raises(NetworkError):
            await client.call("wall.post", {"owner_id": -1, "message": "hi"})
    assert route.call_count == 1


@respx.mock
async def test_messages_send_reuses_the_same_random_id_on_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vk_ai.api.client.asyncio.sleep", lambda _: None)
    route = respx.post("https://api.vk.com/method/messages.send").mock(
        side_effect=[httpx.Response(500), httpx.Response(200, json={"response": 42})]
    )
    async with VKClient(token_provider, retries=2) as client:
        assert await client.call("messages.send", {"peer_id": 1, "message": "hi"}) == 42

    bodies = [dict(httpx.QueryParams(call.request.content.decode())) for call in route.calls]
    assert bodies[0]["random_id"] == bodies[1]["random_id"]
    assert bodies[0]["random_id"] != "0"


@respx.mock
async def test_retries_are_exhausted_and_the_last_error_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vk_ai.api.client.asyncio.sleep", lambda _: None)
    route = respx.post("https://api.vk.com/method/users.get").mock(return_value=httpx.Response(503))
    async with VKClient(token_provider, retries=2) as client:
        with pytest.raises(NetworkError):
            await client.call("users.get")
    assert route.call_count == 3  # initial attempt + 2 retries
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_retry.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `retry.py`**

```python
"""Retry policy.

Writes are never replayed blindly. The single exception is messages.send, where VK
provides random_id and deduplicates identical requests itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from random import Random
from typing import Final

from vk_ai.exceptions import NetworkError, VKAPIError
from vk_ai.registry.lookup import lookup
from vk_ai.registry.models import Access

RETRYABLE_VK_CODES: Final = frozenset({1, 6, 10})
IDEMPOTENT_WRITE_METHODS: Final = frozenset({"messages.send"})


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    retries: int = 3
    base: float = 0.5
    max_delay: float = 8.0


def is_retryable(error: Exception) -> bool:
    if isinstance(error, VKAPIError):
        return error.code in RETRYABLE_VK_CODES
    if isinstance(error, NetworkError):
        if error.status_code is None:
            return True  # transport-level failure
        return error.status_code == 429 or 500 <= error.status_code < 600
    return False


def method_allows_retry(method: str) -> bool:
    if method in IDEMPOTENT_WRITE_METHODS:
        return True
    info = lookup(method)
    return info is not None and info.access is Access.READ


def backoff_delay(attempt: int, *, base: float = 0.5, max_delay: float = 8.0, rng: Random | None = None) -> float:
    generator = rng or Random()
    capped = min(base * (2**attempt), max_delay)
    return capped * (0.5 + generator.random() / 2)
```

- [ ] **Step 4: Подключить повторы в `VKClient`**

Требования:
- `import asyncio` в `client.py` — тесты подменяют именно `vk_ai.api.client.asyncio.sleep`.
- Перед первой попыткой: если метод в `IDEMPOTENT_WRITE_METHODS` и `random_id` не задан вызывающим — сгенерировать один раз (`random.SystemRandom().randint(1, 2**31 - 1)`) и использовать во всех попытках.
- Цикл: `for attempt in range(retries + 1)`. На исключении — повторять только если `is_retryable(err) and method_allows_retry(method) and attempt < retries`, иначе `raise`.
- `VKRateLimitError` с известным интервалом ожидания — спать указанное время вместо расчётного backoff.

- [ ] **Step 5: Прогнать тесты**

Run: `uv run pytest tests/unit/test_retry.py tests/unit/test_client.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/vk_ai/api/retry.py src/vk_ai/api/client.py tests/unit/test_retry.py
git commit -m "Add retry policy with write-safety guard"
```

---

### Task 9: Пагинация

**Files:**
- Create: `src/vk_ai/api/pagination.py`
- Test: `tests/unit/test_pagination.py`

**Interfaces:**
- Consumes: `VKClient`, `constants.DEFAULT_PAGE_SIZE`, `DEFAULT_MAX_ITEMS`.
- Produces: `async paginate(client, method, params, *, limit=None, offset=0, page_size=DEFAULT_PAGE_SIZE, max_items=DEFAULT_MAX_ITEMS) -> AsyncIterator[Any]`; `PaginationResult` (dataclass: `items: list[Any]`, `count: int | None`, `truncated: bool`); `async collect(...) -> PaginationResult`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_pagination.py`:
```python
import httpx
import pytest
import respx

from vk_ai.api.client import VKClient
from vk_ai.api.pagination import collect, paginate

TOKEN = "vk1.a." + "p" * 60


async def token_provider() -> str:
    return TOKEN


def page(items: list[int], count: int) -> httpx.Response:
    return httpx.Response(200, json={"response": {"count": count, "items": items}})


@respx.mock
async def test_walks_every_page() -> None:
    respx.post("https://api.vk.com/method/friends.get").mock(
        side_effect=[page([1, 2], 5), page([3, 4], 5), page([5], 5)]
    )
    async with VKClient(token_provider, retries=0) as client:
        got = [x async for x in paginate(client, "friends.get", {}, page_size=2)]
    assert got == [1, 2, 3, 4, 5]


@respx.mock
async def test_stops_on_empty_page_even_if_count_lies() -> None:
    respx.post("https://api.vk.com/method/friends.get").mock(
        side_effect=[page([1], 999), page([], 999)]
    )
    async with VKClient(token_provider, retries=0) as client:
        got = [x async for x in paginate(client, "friends.get", {}, page_size=1)]
    assert got == [1]


@respx.mock
async def test_limit_stops_early_and_sends_no_extra_request() -> None:
    route = respx.post("https://api.vk.com/method/friends.get").mock(side_effect=[page([1, 2, 3], 100)])
    async with VKClient(token_provider, retries=0) as client:
        got = [x async for x in paginate(client, "friends.get", {}, limit=2, page_size=3)]
    assert got == [1, 2]
    assert route.call_count == 1


@respx.mock
async def test_max_items_is_a_hard_safety_stop() -> None:
    respx.post("https://api.vk.com/method/friends.get").mock(
        side_effect=[page([1, 2], 1000), page([3, 4], 1000)]
    )
    async with VKClient(token_provider, retries=0) as client:
        result = await collect(client, "friends.get", {}, page_size=2, max_items=3)
    assert result.items == [1, 2, 3]
    assert result.truncated is True
    assert result.count == 1000


@respx.mock
async def test_not_truncated_when_everything_fits() -> None:
    respx.post("https://api.vk.com/method/friends.get").mock(side_effect=[page([1, 2], 2)])
    async with VKClient(token_provider, retries=0) as client:
        result = await collect(client, "friends.get", {}, page_size=100)
    assert result.truncated is False


@respx.mock
async def test_offset_is_forwarded_and_advances() -> None:
    route = respx.post("https://api.vk.com/method/friends.get").mock(
        side_effect=[page([1], 3), page([2], 3), page([3], 3)]
    )
    async with VKClient(token_provider, retries=0) as client:
        [x async for x in paginate(client, "friends.get", {}, offset=10, page_size=1)]
    offsets = [dict(httpx.QueryParams(c.request.content.decode()))["offset"] for c in route.calls]
    assert offsets == ["10", "11", "12"]


@respx.mock
async def test_bare_list_response_is_supported() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(
        side_effect=[httpx.Response(200, json={"response": [1, 2]}), httpx.Response(200, json={"response": []})]
    )
    async with VKClient(token_provider, retries=0) as client:
        got = [x async for x in paginate(client, "users.get", {}, page_size=2)]
    assert got == [1, 2]
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_pagination.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `pagination.py`**

Требования:
- Асинхронный генератор — большие выборки не собираются в память целиком.
- Ответ может быть `{"count": N, "items": [...]}` либо голым списком; поддержать оба.
- На каждой итерации в `params` кладутся `offset` и `count = min(page_size, оставшееся)`.
- Останов при: пустом `items`, достижении `limit`, достижении `max_items`, достижении `count` из ответа VK.
- `collect()` возвращает `PaginationResult` с честным `truncated` — выставляется, когда остановились из-за `max_items`, а данные ещё оставались. **Молчаливого усечения быть не должно.**

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_pagination.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/api/pagination.py tests/unit/test_pagination.py
git commit -m "Add offset pagination with safety cap"
```

---

### Task 10: Хранилище учётных данных

**Files:**
- Create: `src/vk_ai/auth/__init__.py`, `src/vk_ai/auth/models.py`, `src/vk_ai/auth/storage.py`
- Test: `tests/unit/test_auth_storage.py`

**Interfaces:**
- Consumes: `constants.APP_NAME`, `exceptions.AuthenticationError`, `registry.models.TokenKind`.
- Produces: `StoredCredentials` (Pydantic, поля по спеке 7.1); `CredentialStore` (Protocol: `load(profile) -> StoredCredentials | None`, `save(profile, creds) -> None`, `delete(profile) -> None`, `available: bool`, `name: str`); `KeyringStore`, `FileStore`, `EnvStore`; `resolve_store(*, env: Mapping[str, str], data_dir: Path | None = None) -> CredentialStore`; `credentials_dir() -> Path`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_auth_storage.py`:
```python
import json
import stat
from pathlib import Path

import pytest

from vk_ai.auth.models import StoredCredentials
from vk_ai.auth.storage import EnvStore, FileStore, KeyringStore, resolve_store
from vk_ai.registry.models import TokenKind

TOKEN = "vk1.a." + "k" * 60


def creds(token: str = TOKEN) -> StoredCredentials:
    return StoredCredentials(access_token=token, kind=TokenKind.USER)


def test_secrets_are_not_exposed_by_repr() -> None:
    c = creds()
    assert TOKEN not in repr(c)
    assert TOKEN not in str(c)
    assert c.access_token.get_secret_value() == TOKEN


def test_file_store_roundtrip(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    assert store.load("default") is None
    store.save("default", creds())
    loaded = store.load("default")
    assert loaded is not None
    assert loaded.access_token.get_secret_value() == TOKEN
    store.delete("default")
    assert store.load("default") is None


def test_file_store_uses_strict_permissions(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.save("default", creds())
    path = tmp_path / "default.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_file_store_isolates_profiles(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.save("personal", creds("token-personal"))
    store.save("work", creds("token-work"))
    assert store.load("personal").access_token.get_secret_value() == "token-personal"  # type: ignore[union-attr]
    assert store.load("work").access_token.get_secret_value() == "token-work"  # type: ignore[union-attr]


def test_file_store_survives_corrupted_json(tmp_path: Path) -> None:
    (tmp_path / "default.json").write_text("{not json")
    assert FileStore(tmp_path).load("default") is None


def test_env_store_reads_vk_token() -> None:
    store = EnvStore({"VK_TOKEN": TOKEN})
    loaded = store.load("anything")
    assert loaded is not None
    assert loaded.access_token.get_secret_value() == TOKEN


def test_env_store_is_read_only() -> None:
    with pytest.raises(Exception):
        EnvStore({"VK_TOKEN": TOKEN}).save("default", creds())


def test_env_store_wins_over_keyring(tmp_path: Path) -> None:
    store = resolve_store(env={"VK_TOKEN": TOKEN}, data_dir=tmp_path)
    assert isinstance(store, EnvStore)


def test_keyring_is_skipped_when_disabled(tmp_path: Path) -> None:
    store = resolve_store(env={"VK_AI_NO_KEYRING": "1"}, data_dir=tmp_path)
    assert isinstance(store, FileStore)


def test_keyring_store_namespaces_by_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: dict[tuple[str, str], str] = {}
    monkeypatch.setattr("keyring.set_password", lambda s, u, p: saved.__setitem__((s, u), p))
    monkeypatch.setattr("keyring.get_password", lambda s, u: saved.get((s, u)))
    store = KeyringStore()
    store.save("work", creds("token-work"))
    assert ("vk-ai-cli-mcp", "work") in saved
    assert json.loads(saved[("vk-ai-cli-mcp", "work")])["access_token"] == "token-work"
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_auth_storage.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `models.py` и `storage.py`**

`StoredCredentials`: поля `access_token: SecretStr`, `refresh_token: SecretStr | None = None`, `device_id: str | None = None`, `expires_at: datetime | None = None`, `kind: TokenKind = TokenKind.UNKNOWN`, `scope: str | None = None`, `owner_id: int | None = None`. Сериализация в хранилище — через `model_dump()` с раскрытием `SecretStr` (`.get_secret_value()`); обратно — обычная валидация.

`resolve_store` — порядок: `VK_TOKEN` в env → `EnvStore`; `VK_AI_NO_KEYRING` не выставлен и `keyring` рабочий (проба `keyring.get_keyring()` в `try/except`) → `KeyringStore`; иначе `FileStore` с однократным предупреждением в stderr.

`FileStore`: каталог создаётся с `0o700`, файл пишется через временный файл и `os.chmod(path, 0o600)` до `os.replace`. Битый JSON → `None`, не исключение.

`EnvStore.save`/`delete` бросают `AuthenticationError` — токен из окружения не редактируется.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_auth_storage.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/auth tests/unit/test_auth_storage.py
git commit -m "Add credential storage with keyring fallback"
```

---

### Task 11: VK ID OAuth (PKCE + локальный redirect + refresh)

**Files:**
- Create: `src/vk_ai/auth/oauth.py`
- Test: `tests/unit/test_auth_oauth.py`

**Interfaces:**
- Consumes: `constants.VK_ID_*`, `exceptions.AuthenticationError`, `auth.models.StoredCredentials`.
- Produces: `generate_pkce() -> tuple[str, str]` (verifier, challenge); `build_authorize_url(*, client_id, redirect_uri, state, challenge, scope) -> str`; `async exchange_code(*, client_id, code, code_verifier, device_id, redirect_uri, state, transport=None) -> StoredCredentials`; `async refresh_credentials(creds, *, client_id, transport=None) -> StoredCredentials`; `async run_login_flow(*, client_id, scope, port, open_browser=True, timeout=300.0) -> StoredCredentials`; `LocalRedirectServer`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_auth_oauth.py`:
```python
import base64
import hashlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from vk_ai.auth.models import StoredCredentials
from vk_ai.auth.oauth import (
    build_authorize_url,
    exchange_code,
    generate_pkce,
    refresh_credentials,
)
from vk_ai.exceptions import AuthenticationError

TOKEN_URL = "https://id.vk.ru/oauth2/auth"


def test_pkce_challenge_matches_rfc7636() -> None:
    verifier, challenge = generate_pkce()
    assert 43 <= len(verifier) <= 128
    assert set(verifier) <= set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
    assert challenge == expected.decode("ascii")


def test_pkce_is_fresh_every_call() -> None:
    assert generate_pkce()[0] != generate_pkce()[0]


def test_authorize_url_carries_every_required_parameter() -> None:
    url = build_authorize_url(
        client_id="51234567",
        redirect_uri="http://127.0.0.1:8767/callback",
        state="st",
        challenge="ch",
        scope="friends,offline",
    )
    query = parse_qs(urlparse(url).query)
    assert url.startswith("https://id.vk.ru/authorize?")
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["51234567"]
    assert query["code_challenge"] == ["ch"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["http://127.0.0.1:8767/callback"]
    assert query["state"] == ["st"]
    assert query["scope"] == ["friends,offline"]


@respx.mock
async def test_exchange_code_posts_form_without_client_secret() -> None:
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600, "user_id": 1},
        )
    )
    creds = await exchange_code(
        client_id="51234567",
        code="the-code",
        code_verifier="the-verifier",
        device_id="dev-1",
        redirect_uri="http://127.0.0.1:8767/callback",
        state="st",
    )
    body = dict(httpx.QueryParams(route.calls.last.request.content.decode()))
    assert body["grant_type"] == "authorization_code"
    assert body["code_verifier"] == "the-verifier"
    assert body["device_id"] == "dev-1"
    assert "client_secret" not in body  # CLI is a public client
    assert creds.access_token.get_secret_value() == "at"
    assert creds.refresh_token is not None
    assert creds.device_id == "dev-1"
    assert creds.expires_at is not None


@respx.mock
async def test_exchange_failure_raises_authentication_error() -> None:
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant", "error_description": "expired"})
    )
    with pytest.raises(AuthenticationError, match="invalid_grant"):
        await exchange_code(
            client_id="1", code="c", code_verifier="v", device_id="d",
            redirect_uri="http://127.0.0.1:8767/callback", state="s",
        )


@respx.mock
async def test_refresh_sends_the_refresh_grant() -> None:
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "at2", "refresh_token": "rt2", "expires_in": 3600})
    )
    old = StoredCredentials(
        access_token="at1", refresh_token="rt1", device_id="dev-1",
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    new = await refresh_credentials(old, client_id="51234567")
    body = dict(httpx.QueryParams(route.calls.last.request.content.decode()))
    assert body["grant_type"] == "refresh_token"
    assert body["refresh_token"] == "rt1"
    assert body["device_id"] == "dev-1"
    assert new.access_token.get_secret_value() == "at2"
    assert new.refresh_token.get_secret_value() == "rt2"  # type: ignore[union-attr]


async def test_refresh_without_refresh_token_is_an_error() -> None:
    with pytest.raises(AuthenticationError, match="vk-ai auth login"):
        await refresh_credentials(StoredCredentials(access_token="at"), client_id="1")


@respx.mock
async def test_secrets_never_appear_in_the_error_text() -> None:
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(500, text="server said secret-verifier-xyz"))
    with pytest.raises(AuthenticationError) as excinfo:
        await exchange_code(
            client_id="1", code="c", code_verifier="secret-verifier-xyz", device_id="d",
            redirect_uri="http://127.0.0.1:8767/callback", state="s",
        )
    assert "secret-verifier-xyz" not in str(excinfo.value)
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_auth_oauth.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `oauth.py`**

```python
def generate_pkce() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) per RFC 7636, method S256."""
    alphabet = string.ascii_letters + string.digits + "_-"
    verifier = "".join(secrets.choice(alphabet) for _ in range(64))
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge
```

`run_login_flow`, по шагам:
1. `verifier, challenge = generate_pkce()`, `state = secrets.token_urlsafe(24)`.
2. Поднять `LocalRedirectServer` на `127.0.0.1:<port>` — **порт фиксированный**. VK ID сверяет `redirect_uri` со списком в настройках приложения, поэтому «взять первый свободный порт» гарантированно сломает вход. Порт занят → `AuthenticationError` с предложением `--redirect-port` и напоминанием добавить новый URI в настройки приложения.
3. `redirect_uri = f"http://127.0.0.1:{port}/callback"`.
4. Напечатать URL **в stderr** и, если `open_browser`, вызвать `webbrowser.open`.
5. Дождаться GET `/callback` с `code`, `device_id`, `state`; таймаут `timeout` секунд.
6. Сверить `state` через `hmac.compare_digest`. Несовпадение → `AuthenticationError`, обмен **не выполняется**.
7. Ответить в браузер простой HTML-страницей и остановить сервер.
8. `exchange_code(...)`.

`exchange_code` / `refresh_credentials`: `POST` на `VK_ID_TOKEN_URL`, `data=` form-urlencoded, `client_secret` не отправляется. `expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)`; `expires_in == 0` → `expires_at = None` (бессрочный). Любая ошибка → `AuthenticationError`, текст которой прогнан через `redact()`; тело ответа обрезается до 200 символов.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_auth_oauth.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/auth/oauth.py tests/unit/test_auth_oauth.py
git commit -m "Add VK ID OAuth login with PKCE"
```

---

### Task 12: Legacy direct grant (логин/пароль)

**Files:**
- Create: `src/vk_ai/auth/direct.py`
- Test: `tests/unit/test_auth_direct.py`

**Interfaces:**
- Consumes: `constants.VK_OAUTH_DIRECT_URL`, `exceptions.AuthenticationError`, `exceptions.VKCaptchaError`.
- Produces: `async direct_login(*, client_id, client_secret, username, password, scope=None, two_factor_code=None, transport=None) -> StoredCredentials`; `TwoFactorRequired(Exception)`; `CaptchaRequired(Exception)` с `captcha_sid`, `captcha_img`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_auth_direct.py`:
```python
import httpx
import pytest
import respx

from vk_ai.auth.direct import CaptchaRequired, TwoFactorRequired, direct_login
from vk_ai.exceptions import AuthenticationError

URL = "https://oauth.vk.com/token"
KWARGS = {"client_id": "123", "client_secret": "sekret", "username": "u", "password": "p"}


@respx.mock
async def test_successful_login_returns_credentials() -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(200, json={"access_token": "at", "user_id": 7, "expires_in": 0})
    )
    creds = await direct_login(**KWARGS)  # type: ignore[arg-type]
    assert creds.access_token.get_secret_value() == "at"
    assert creds.owner_id == 7
    assert creds.expires_at is None  # expires_in 0 means no expiry
    body = dict(httpx.QueryParams(route.calls.last.request.content.decode()))
    assert body["grant_type"] == "password"
    assert body["2fa_supported"] == "1"


@respx.mock
async def test_two_factor_is_surfaced_not_swallowed() -> None:
    respx.post(URL).mock(
        return_value=httpx.Response(401, json={"error": "need_validation", "validation_type": "2fa_sms"})
    )
    with pytest.raises(TwoFactorRequired):
        await direct_login(**KWARGS)  # type: ignore[arg-type]


@respx.mock
async def test_two_factor_code_is_forwarded() -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(200, json={"access_token": "at", "expires_in": 0}))
    await direct_login(**KWARGS, two_factor_code="123456")  # type: ignore[arg-type]
    assert dict(httpx.QueryParams(route.calls.last.request.content.decode()))["code"] == "123456"


@respx.mock
async def test_captcha_stops_the_flow_and_is_never_solved() -> None:
    respx.post(URL).mock(
        return_value=httpx.Response(
            401,
            json={"error": "need_captcha", "captcha_sid": "9", "captcha_img": "https://api.vk.com/captcha.php?sid=9"},
        )
    )
    with pytest.raises(CaptchaRequired) as excinfo:
        await direct_login(**KWARGS)  # type: ignore[arg-type]
    assert excinfo.value.captcha_sid == "9"
    assert "captcha.php" in excinfo.value.captcha_img


@respx.mock
async def test_invalid_credentials_raise_authentication_error() -> None:
    respx.post(URL).mock(
        return_value=httpx.Response(401, json={"error": "invalid_client", "error_description": "bad login"})
    )
    with pytest.raises(AuthenticationError):
        await direct_login(**KWARGS)  # type: ignore[arg-type]


@respx.mock
async def test_password_never_leaks_into_the_error() -> None:
    respx.post(URL).mock(return_value=httpx.Response(500, text="failed for hunter2"))
    with pytest.raises(AuthenticationError) as excinfo:
        await direct_login(**{**KWARGS, "password": "hunter2"})  # type: ignore[arg-type]
    assert "hunter2" not in str(excinfo.value)
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_auth_direct.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `direct.py`**

Требования:
- `POST` на `VK_OAUTH_DIRECT_URL`, form-urlencoded: `grant_type=password`, `client_id`, `client_secret`, `username`, `password`, `2fa_supported=1`, опционально `scope`, `code`.
- `error == "need_validation"` → `TwoFactorRequired` (несёт `validation_type`, `phone_mask`, если пришли).
- `error == "need_captcha"` → `CaptchaRequired` с `captcha_sid` и `captcha_img`. **Captcha не решается и не обходится ни при каких условиях.** Никаких сторонних сервисов распознавания.
- Прочие ошибки → `AuthenticationError`; текст прогоняется через `redact()`, тело ответа обрезается до 200 символов, пароль в сообщение не попадает никогда.
- `kind = TokenKind.USER`, `owner_id` из `user_id`, `expires_in == 0` → `expires_at = None`.
- В docstring модуля зафиксировать честно: VK допускает к этому endpoint преимущественно свои официальные клиенты, поэтому со сторонним приложением метод может не сработать; значения официальных `client_id`/`client_secret` в коде не приводятся.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_auth_direct.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/auth/direct.py tests/unit/test_auth_direct.py
git commit -m "Add legacy direct grant login"
```

---

### Task 13: AuthManager и авто-refresh

**Files:**
- Create: `src/vk_ai/auth/manager.py`
- Test: `tests/unit/test_auth_manager.py`

**Interfaces:**
- Consumes: `auth.storage`, `auth.oauth.refresh_credentials`, `exceptions.AuthenticationError`.
- Produces: `AuthManager(store, *, profile, client_id=None)` с атрибутами `profile: str` и `store: CredentialStore` (читаются в Task 15) и методами `async get_access_token() -> str`, `load() -> StoredCredentials | None`, `save(creds) -> None`, `delete() -> None`, `async force_refresh() -> str`, `describe() -> dict[str, Any]` (без секретов).

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_auth_manager.py`:
```python
import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from vk_ai.auth.manager import AuthManager
from vk_ai.auth.models import StoredCredentials
from vk_ai.auth.storage import FileStore
from vk_ai.exceptions import AuthenticationError


def manager(tmp_path, profile: str = "default") -> AuthManager:  # noqa: ANN001
    return AuthManager(FileStore(tmp_path), profile=profile, client_id="51234567")


async def test_missing_token_tells_the_user_what_to_do(tmp_path) -> None:  # noqa: ANN001
    with pytest.raises(AuthenticationError, match="vk-ai auth"):
        await manager(tmp_path).get_access_token()


async def test_token_without_expiry_is_returned_as_is(tmp_path) -> None:  # noqa: ANN001
    mgr = manager(tmp_path)
    mgr.save(StoredCredentials(access_token="forever"))
    assert await mgr.get_access_token() == "forever"


async def test_valid_token_is_not_refreshed(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    mgr = manager(tmp_path)
    mgr.save(StoredCredentials(access_token="still-good", expires_at=datetime.now(UTC) + timedelta(hours=1)))

    async def boom(*args: object, **kwargs: object) -> StoredCredentials:
        raise AssertionError("must not refresh a live token")

    monkeypatch.setattr("vk_ai.auth.manager.refresh_credentials", boom)
    assert await mgr.get_access_token() == "still-good"


async def test_expired_token_is_refreshed_and_persisted(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    mgr = manager(tmp_path)
    mgr.save(
        StoredCredentials(
            access_token="old", refresh_token="rt", device_id="dev",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
    )

    async def fake_refresh(creds, *, client_id, transport=None):  # noqa: ANN001, ANN202
        return StoredCredentials(
            access_token="fresh", refresh_token="rt2", device_id="dev",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    monkeypatch.setattr("vk_ai.auth.manager.refresh_credentials", fake_refresh)
    assert await mgr.get_access_token() == "fresh"
    assert mgr.load().access_token.get_secret_value() == "fresh"  # type: ignore[union-attr]


async def test_token_expiring_within_the_skew_is_refreshed(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    mgr = manager(tmp_path)
    mgr.save(
        StoredCredentials(
            access_token="old", refresh_token="rt", device_id="dev",
            expires_at=datetime.now(UTC) + timedelta(seconds=30),
        )
    )
    calls = 0

    async def fake_refresh(creds, *, client_id, transport=None):  # noqa: ANN001, ANN202
        nonlocal calls
        calls += 1
        return StoredCredentials(access_token="fresh", refresh_token="rt", device_id="dev")

    monkeypatch.setattr("vk_ai.auth.manager.refresh_credentials", fake_refresh)
    await mgr.get_access_token()
    assert calls == 1


async def test_expired_token_without_refresh_token_asks_for_login(tmp_path) -> None:  # noqa: ANN001
    mgr = manager(tmp_path)
    mgr.save(StoredCredentials(access_token="old", expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    with pytest.raises(AuthenticationError, match="vk-ai auth login"):
        await mgr.get_access_token()


async def test_concurrent_calls_refresh_only_once(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    mgr = manager(tmp_path)
    mgr.save(
        StoredCredentials(
            access_token="old", refresh_token="rt", device_id="dev",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
    )
    calls = 0

    async def fake_refresh(creds, *, client_id, transport=None):  # noqa: ANN001, ANN202
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return StoredCredentials(
            access_token="fresh", refresh_token="rt", device_id="dev",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    monkeypatch.setattr("vk_ai.auth.manager.refresh_credentials", fake_refresh)
    tokens = await asyncio.gather(*(mgr.get_access_token() for _ in range(5)))
    assert tokens == ["fresh"] * 5
    assert calls == 1


def test_describe_never_exposes_the_token(tmp_path) -> None:  # noqa: ANN001
    mgr = manager(tmp_path)
    secret = "vk1.a." + "d" * 60
    mgr.save(StoredCredentials(access_token=secret, scope="friends"))
    described = mgr.describe()
    assert secret not in str(described)
    assert described["has_token"] is True
    assert described["scope"] == "friends"
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_auth_manager.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `manager.py`**

Требования:
- `get_access_token()`: нет учётных данных → `AuthenticationError` с текстом, называющим `vk-ai auth login` и `vk-ai auth set-token`; `expires_at is None` → вернуть как есть; `expires_at - now > 60 s` → вернуть как есть; иначе есть `refresh_token` и `device_id` → `refresh_credentials`, сохранить, вернуть; иначе `AuthenticationError` с упоминанием `vk-ai auth login`.
- Обновление под `asyncio.Lock`; **внутри** блокировки перепроверить срок — иначе пять параллельных вызовов сделают пять refresh.
- `force_refresh()` — принудительное обновление, используется клиентом при VK-ошибке 5. Ровно один раз, без рекурсии.
- `describe()` — `{"profile", "store", "has_token", "kind", "scope", "owner_id", "expires_at", "expired"}`. Токена там нет.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_auth_manager.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/auth/manager.py tests/unit/test_auth_manager.py
git commit -m "Add auth manager with automatic refresh"
```

---

### Task 14: Вывод и логирование

**Files:**
- Create: `src/vk_ai/output.py`, `src/vk_ai/logging.py`
- Test: `tests/unit/test_output.py`, `tests/unit/test_logging.py`

**Interfaces:**
- Consumes: `config.OutputMode`, `exceptions.VKAIError`, `redaction.redact`.
- Produces: `Renderer(mode: OutputMode, *, stdout: TextIO, stderr: TextIO, color: bool | None = None)` с `emit(data: Any, *, columns: Sequence[str] | None = None, title: str | None = None) -> None`, `emit_stream(items: Iterable[Any] | AsyncIterable[Any]) -> ...`, `emit_error(error: VKAIError) -> None`, `warn(message: str) -> None`; `setup_logging(*, verbose: bool, quiet: bool) -> None`; `RedactingFilter`.

- [ ] **Step 1: Написать падающие тесты вывода**

`tests/unit/test_output.py`:
```python
import io
import json

from vk_ai.config import OutputMode
from vk_ai.exceptions import VKPermissionError
from vk_ai.output import Renderer


def renderer(mode: OutputMode) -> tuple[Renderer, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    return Renderer(mode, stdout=out, stderr=err, color=False), out, err


def test_json_mode_wraps_in_ok_envelope() -> None:
    r, out, _ = renderer(OutputMode.JSON)
    r.emit({"id": 1})
    assert json.loads(out.getvalue()) == {"ok": True, "data": {"id": 1}}


def test_raw_mode_emits_the_bare_vk_payload() -> None:
    r, out, _ = renderer(OutputMode.RAW)
    r.emit([{"id": 1}])
    assert json.loads(out.getvalue()) == [{"id": 1}]


def test_jsonl_mode_emits_one_object_per_line_without_envelope() -> None:
    r, out, _ = renderer(OutputMode.JSONL)
    r.emit([{"id": 1}, {"id": 2}])
    lines = out.getvalue().strip().split("\n")
    assert [json.loads(line) for line in lines] == [{"id": 1}, {"id": 2}]


def test_machine_modes_never_emit_ansi() -> None:
    for mode in (OutputMode.JSON, OutputMode.JSONL, OutputMode.RAW):
        r, out, _ = renderer(mode)
        r.emit([{"name": "Иван"}])
        assert "\x1b[" not in out.getvalue()


def test_warnings_go_to_stderr_only() -> None:
    r, out, err = renderer(OutputMode.JSON)
    r.warn("results were truncated")
    r.emit({"id": 1})
    assert "truncated" in err.getvalue()
    assert "truncated" not in out.getvalue()
    json.loads(out.getvalue())  # stdout stays valid JSON


def test_error_envelope_is_machine_readable() -> None:
    r, out, err = renderer(OutputMode.JSON)
    r.emit_error(VKPermissionError("denied", code=7, method="wall.post", hint="needs scope 'wall'"))
    payload = json.loads(out.getvalue())
    assert payload["ok"] is False
    assert payload["error"]["type"] == "vk_permission_error"
    assert payload["error"]["code"] == 7
    assert payload["error"]["method"] == "wall.post"
    assert err.getvalue()  # human line duplicated on stderr


def test_error_envelope_never_contains_a_token() -> None:
    token = "vk1.a." + "o" * 60
    r, out, err = renderer(OutputMode.JSON)
    r.emit_error(VKPermissionError("denied", code=7, method="wall.post", params={"access_token": token}))
    assert token not in out.getvalue()
    assert token not in err.getvalue()


def test_table_mode_prints_something_human_readable() -> None:
    r, out, _ = renderer(OutputMode.TABLE)
    r.emit([{"id": 1, "first_name": "Pavel"}], columns=["id", "first_name"])
    assert "Pavel" in out.getvalue()


def test_json_is_utf8_not_escaped() -> None:
    r, out, _ = renderer(OutputMode.JSON)
    r.emit({"city": "Москва"})
    assert "Москва" in out.getvalue()
```

- [ ] **Step 2: Написать падающие тесты логирования**

`tests/unit/test_logging.py`:
```python
import logging

from vk_ai.logging import RedactingFilter

TOKEN = "vk1.a." + "l" * 60


def make_record(msg: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord("vk_ai", logging.DEBUG, __file__, 1, msg, args, None)


def test_filter_redacts_the_message() -> None:
    record = make_record("calling with %s", TOKEN)
    RedactingFilter().filter(record)
    assert TOKEN not in record.getMessage()


def test_filter_redacts_dict_arguments() -> None:
    record = make_record("params=%s", {"access_token": TOKEN})
    RedactingFilter().filter(record)
    assert TOKEN not in record.getMessage()


def test_filter_leaves_normal_messages_alone() -> None:
    record = make_record("calling %s with count=%s", "users.get", 20)
    RedactingFilter().filter(record)
    assert record.getMessage() == "calling users.get with count=20"


def test_logging_goes_to_stderr(capsys) -> None:  # noqa: ANN001
    from vk_ai.logging import setup_logging

    setup_logging(verbose=True, quiet=False)
    logging.getLogger("vk_ai").debug("token is %s", TOKEN)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert TOKEN not in captured.err
```

- [ ] **Step 3: Запустить оба набора — должны упасть**

Run: `uv run pytest tests/unit/test_output.py tests/unit/test_logging.py -v`
Expected: FAIL — модули не найдены

- [ ] **Step 4: Реализовать `output.py` и `logging.py`**

`output.py`:
- `json`: `json.dumps({"ok": True, "data": data}, ensure_ascii=False)` + `\n`.
- `raw`: `json.dumps(data, ensure_ascii=False)` — голая полезная нагрузка VK, без конверта.
- `jsonl`: по строке на элемент, без конверта; для не-коллекции — одна строка.
- `table`: Rich `Table`; `Console(file=stdout, no_color=not color, force_terminal=False)`. Если `color is None` — определять по `stdout.isatty()`.
- `emit_error`: в stdout — конверт `{"ok": false, "error": error.to_dict()}` (в `table`-режиме в stdout ничего не пишется), в stderr — человеческая строка `Error: <message>` и, если есть, `Hint: <hint>`. Обе стороны проходят через `redact()`.
- `warn()` пишет только в stderr, в любом режиме.

`logging.py`:
- `setup_logging` вешает единственный `StreamHandler(sys.stderr)` на логгер `vk_ai` с `RedactingFilter`, `propagate = False`. Уровень: `DEBUG` при `verbose`, `ERROR` при `quiet`, иначе `WARNING`.
- `RedactingFilter.filter` применяет `redact()` к `record.args` и к `record.msg`, возвращает `True`.
- Функция идемпотентна: повторный вызов не плодит обработчики.

- [ ] **Step 5: Прогнать тесты**

Run: `uv run pytest tests/unit/test_output.py tests/unit/test_logging.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/vk_ai/output.py src/vk_ai/logging.py tests/unit/test_output.py tests/unit/test_logging.py
git commit -m "Add output renderer and redacting logging"
```

---

### Task 15: AppContext и фабрика клиента

**Files:**
- Create: `src/vk_ai/context.py`
- Test: `tests/unit/test_context.py`

**Interfaces:**
- Consumes: `config.Settings`, `auth.storage.resolve_store`, `auth.manager.AuthManager`, `api.client.VKClient`.
- Produces: `AppContext` (frozen dataclass: `settings`, `auth`, `renderer`) с `client() -> AbstractAsyncContextManager[VKClient]`; `build_context(*, settings, env=None, stdout=None, stderr=None, transport=None) -> AppContext`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_context.py`:
```python
import httpx
import pytest

from vk_ai.auth.models import StoredCredentials
from vk_ai.config import load_settings
from vk_ai.context import build_context
from vk_ai.exceptions import AuthenticationError

TOKEN = "vk1.a." + "c" * 60


def context(tmp_path, **env: str):  # noqa: ANN001, ANN201
    settings = load_settings(cli={}, env=env, config_path=tmp_path / "config.toml")
    return build_context(settings=settings, env={"VK_AI_NO_KEYRING": "1", **env})


async def test_client_uses_the_stored_token(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("HOME", str(tmp_path))
    ctx = context(tmp_path, VK_TOKEN=TOKEN)

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"response": 1})

    ctx = build_context(
        settings=ctx.settings,
        env={"VK_TOKEN": TOKEN, "VK_AI_NO_KEYRING": "1"},
        transport=httpx.MockTransport(handler),
    )
    async with ctx.client() as client:
        assert await client.call("utils.getServerTime") == 1
    assert captured[0].headers["Authorization"] == f"Bearer {TOKEN}"


async def test_missing_token_fails_before_any_request(tmp_path) -> None:  # noqa: ANN001
    ctx = context(tmp_path)
    with pytest.raises(AuthenticationError):
        async with ctx.client() as client:
            await client.call("users.get")


async def test_each_call_gets_a_fresh_client_that_closes(tmp_path) -> None:  # noqa: ANN001
    ctx = build_context(
        settings=load_settings(cli={}, env={}, config_path=tmp_path / "c.toml"),
        env={"VK_TOKEN": TOKEN, "VK_AI_NO_KEYRING": "1"},
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"response": 1})),
    )
    async with ctx.client() as client:
        inner = client
    assert inner.is_closed


def test_profile_reaches_the_auth_manager(tmp_path) -> None:  # noqa: ANN001
    settings = load_settings(cli={"profile": "work"}, env={}, config_path=tmp_path / "c.toml")
    ctx = build_context(settings=settings, env={"VK_AI_NO_KEYRING": "1"})
    assert ctx.auth.profile == "work"


def test_context_holds_no_token(tmp_path) -> None:  # noqa: ANN001
    ctx = build_context(
        settings=load_settings(cli={}, env={}, config_path=tmp_path / "c.toml"),
        env={"VK_TOKEN": TOKEN, "VK_AI_NO_KEYRING": "1"},
    )
    assert TOKEN not in repr(ctx)
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_context.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать `context.py`**

Требования:
- `AppContext` — `@dataclass(frozen=True, slots=True)`; `repr` не раскрывает секретов (в нём только настройки, профиль и имя хранилища).
- `client()` — `@asynccontextmanager`, создаёт `VKClient(self.auth.get_access_token, api_version=…, timeout=…, retries=…, lang=…, transport=…)` и закрывает его на выходе. Никаких глобальных singleton.
- `VKClient` получает **корутину** `auth.get_access_token`, а не строку — так авто-refresh работает прозрачно для клиента.
- `VKClient` должен выставлять свойство `is_closed`, проксирующее состояние `httpx.AsyncClient` (добавить в Task 6, если не сделано).
- `transport` пробрасывается насквозь — это единственная точка подмены HTTP в тестах CLI и MCP.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_context.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/context.py tests/unit/test_context.py
git commit -m "Add app context and client factory"
```

---

### Task 16: Service layer

**Files:**
- Create: `src/vk_ai/services/__init__.py`, `models.py`, `generic.py`, `users.py`, `friends.py`, `groups.py`, `wall.py`, `messages.py`, `photos.py`, `video.py`
- Test: `tests/unit/test_services.py`

**Interfaces:**
- Consumes: `api.client.VKClient`, `api.pagination.collect`, `registry`.
- Produces: Pydantic-модели `VKUser`, `VKGroup`, `VKWallPost`, `VKMessage`, `VKConversation`, `VKPhotoAlbum`, `VKPhoto`, `VKVideo` (все с `extra="allow"`); async-функции:
  - `users.get_users(client, user_ids, fields=None) -> list[VKUser]`, `users.search_users(client, query, *, count=20, offset=0, fields=None) -> PaginationResult`, `users.get_current_user(client, fields=None) -> VKUser`
  - Все пагинируемые сервисы принимают один и тот же набор `**paging`: `count: int | None = None`, `offset: int = 0`, `fetch_all: bool = False`, `page_size: int = DEFAULT_PAGE_SIZE`, `max_items: int = DEFAULT_MAX_ITEMS`. Держать имена одинаковыми во всех модулях — CLI и MCP пробрасывают их насквозь.
  - `friends.get_friends(client, user_id=None, *, count=None, offset=0, fetch_all=False, page_size=DEFAULT_PAGE_SIZE, max_items=DEFAULT_MAX_ITEMS) -> PaginationResult`, `friends.get_mutual(client, source_uid, target_uid) -> list[int]`
  - `groups.get_groups(client, user_id=None, **paging) -> PaginationResult`, `groups.get_group_by_id(client, group_ids, fields=None) -> list[VKGroup]`, `groups.search_groups(client, query, **paging) -> PaginationResult`, `groups.get_members(client, group_id, **paging) -> PaginationResult`
  - `wall.get_wall(client, owner_id=None, domain=None, **paging) -> PaginationResult`, `wall.search_wall(client, owner_id, query, **paging) -> PaginationResult`, `wall.post_to_wall(client, owner_id, message, **kw) -> dict`, `wall.delete_post(client, owner_id, post_id) -> dict`
  - `messages.get_conversations(client, **paging) -> PaginationResult`, `messages.get_history(client, peer_id, **paging) -> PaginationResult`, `messages.send_message(client, peer_id, message, **kw) -> int`
  - `photos.get_albums(client, owner_id=None, **paging) -> PaginationResult`, `photos.get_photos(client, owner_id, album_id, **paging) -> PaginationResult`
  - `video.get_videos(client, owner_id=None, **paging) -> PaginationResult`, `video.search_videos(client, query, **paging) -> PaginationResult`
  - `generic.call_method(client, method, params) -> Any`, `generic.call_method_raw(client, method, params) -> dict`

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_services.py`:
```python
import inspect
from pathlib import Path

import httpx
import pytest
import respx

from vk_ai.api.client import VKClient
from vk_ai.services import friends, generic, messages, users, wall
from vk_ai.services.models import VKUser

TOKEN = "vk1.a." + "s" * 60


async def token_provider() -> str:
    return TOKEN


def client() -> VKClient:
    return VKClient(token_provider, retries=0)


def test_services_never_import_presentation_libraries() -> None:
    root = Path("src/vk_ai/services")
    for path in root.glob("*.py"):
        source = path.read_text()
        for forbidden in ("import typer", "import rich", "from rich", "from typer", "import mcp", "from mcp"):
            assert forbidden not in source, f"{path} must not depend on {forbidden}"


def test_every_service_function_is_async() -> None:
    for module in (users, friends, wall, messages, generic):
        for name, obj in vars(module).items():
            if callable(obj) and not name.startswith("_") and getattr(obj, "__module__", "") == module.__name__:
                assert inspect.iscoroutinefunction(obj), f"{module.__name__}.{name} must be async"


@respx.mock
async def test_get_users_parses_into_models() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 1, "first_name": "Pavel", "last_name": "D"}]})
    )
    async with client() as c:
        result = await users.get_users(c, ["1"])
    assert result[0].id == 1
    assert result[0].first_name == "Pavel"


@respx.mock
async def test_models_tolerate_unknown_fields() -> None:
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 1, "brand_new_field_from_vk": "x"}]})
    )
    async with client() as c:
        result = await users.get_users(c, ["1"])
    assert result[0].id == 1
    assert result[0].model_extra is not None


@respx.mock
async def test_get_current_user_sends_no_ids() -> None:
    route = respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 7}]})
    )
    async with client() as c:
        me = await users.get_current_user(c)
    assert me.id == 7
    assert "user_ids" not in dict(httpx.QueryParams(route.calls.last.request.content.decode()))


@respx.mock
async def test_send_message_generates_random_id() -> None:
    route = respx.post("https://api.vk.com/method/messages.send").mock(
        return_value=httpx.Response(200, json={"response": 123})
    )
    async with client() as c:
        assert await messages.send_message(c, peer_id=1, message="hi") == 123
    body = dict(httpx.QueryParams(route.calls.last.request.content.decode()))
    assert int(body["random_id"]) != 0


@respx.mock
async def test_generic_call_passes_arbitrary_methods_through() -> None:
    respx.post("https://api.vk.com/method/utils.getServerTime").mock(
        return_value=httpx.Response(200, json={"response": 1700000000})
    )
    async with client() as c:
        assert await generic.call_method(c, "utils.getServerTime", {}) == 1700000000


@respx.mock
async def test_paged_service_reports_truncation() -> None:
    respx.post("https://api.vk.com/method/friends.get").mock(
        side_effect=[
            httpx.Response(200, json={"response": {"count": 500, "items": [1, 2]}}),
            httpx.Response(200, json={"response": {"count": 500, "items": [3, 4]}}),
        ]
    )
    async with client() as c:
        result = await friends.get_friends(c, fetch_all=True, page_size=2, max_items=3)
    assert result.truncated is True
    assert len(result.items) == 3


def test_user_model_ignores_nothing_but_validates_id() -> None:
    with pytest.raises(Exception):
        VKUser(id="not-an-int")  # type: ignore[arg-type]
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_services.py -v`
Expected: FAIL — модули не найдены

- [ ] **Step 3: Реализовать модели и сервисы**

Требования:
- Все модели: `model_config = ConfigDict(extra="allow")`. Обязательное поле — только `id`; остальное опционально, потому что VK отдаёт разный набор в зависимости от `fields` и прав.
- Никаких `print`, `typer`, `rich`, `mcp` — тест это проверяет.
- Пагинируемые сервисы принимают `count`/`offset`/`fetch_all`/`page_size`/`max_items` и возвращают `PaginationResult`.
- `send_message` генерирует `random_id` (`random.SystemRandom().randint(1, 2**31 - 1)`), если он не передан.
- `get_current_user` вызывает `users.get` **без** `user_ids` — VK вернёт владельца токена.
- В docstring каждой функции указывать имя VK-метода и ограничение по типу токена, если оно есть (`messages.*` — только community-токен; `video.search` — scope по спецразрешению).

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_services.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/services tests/unit/test_services.py
git commit -m "Add VK service layer"
```

---

### Task 17: Каркас CLI, глобальные опции и коды выхода

**Files:**
- Create: `src/vk_ai/cli.py`, `src/vk_ai/__main__.py`, `src/vk_ai/commands/__init__.py`, `src/vk_ai/commands/_common.py`
- Test: `tests/unit/test_cli_core.py`

**Interfaces:**
- Consumes: `config.load_settings`, `context.build_context`, `output.Renderer`, `logging.setup_logging`, `exceptions`.
- Produces: `app: typer.Typer`; `main() -> None` (console-script entry point); `_common.handle_errors` (декоратор), `_common.get_context(ctx) -> AppContext`, `_common.run_async(coro) -> Any`, `_common.confirm_destructive(method: str, *, assume_yes: bool, is_tty: bool) -> None`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_cli_core.py`:
```python
import json

from typer.testing import CliRunner

from vk_ai.cli import app
from vk_ai.version import __version__

runner = CliRunner()


def test_root_help_lists_every_group() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for group in ("auth", "api", "users", "friends", "groups", "wall", "messages", "photos", "video", "doctor", "mcp"):
        assert group in result.stdout


def test_version_flag_prints_the_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_unknown_command_exits_with_usage_error() -> None:
    assert runner.invoke(app, ["nope"]).exit_code == 2


def test_bad_output_mode_exits_with_usage_error() -> None:
    assert runner.invoke(app, ["--output", "yaml", "doctor"]).exit_code == 2


def test_missing_token_exits_with_auth_error_and_leaks_nothing(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("VK_AI_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("VK_AI_NO_KEYRING", "1")
    monkeypatch.delenv("VK_TOKEN", raising=False)
    result = runner.invoke(app, ["--json", "users", "get", "1"])
    assert result.exit_code == 3
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["error"]["type"] == "authentication_error"


def test_every_group_help_works() -> None:
    for group in ("auth", "api", "users", "friends", "groups", "wall", "messages", "photos", "video", "mcp"):
        result = runner.invoke(app, [group, "--help"])
        assert result.exit_code == 0, f"{group} --help failed"
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_cli_core.py -v`
Expected: FAIL — модуль не найден

- [ ] **Step 3: Реализовать каркас**

`cli.py`:
- `app = typer.Typer(no_args_is_help=True, add_completion=True, rich_markup_mode="rich")`.
- Root-callback принимает глобальные опции (`--profile`, `--output/-o`, `--json`, `--jsonl`, `--raw`, `--api-version`, `--timeout`, `--retries`, `--verbose/-v`, `--quiet/-q`, `--version`), вызывает `setup_logging`, `load_settings`, `build_context` и кладёт `AppContext` в `ctx.obj`.
- `--json`/`--jsonl`/`--raw` — сахар над `--output`; одновременное указание двух → `typer.BadParameter` (exit 2).
- `main()` — тонкая обёртка `app()`; именно она указана в `[project.scripts]`.
- `__main__.py`: `from vk_ai.cli import main; main()` под `if __name__ == "__main__":`.

`_common.py`:
- `handle_errors` ловит `VKAIError`, зовёт `renderer.emit_error(err)` и `raise typer.Exit(err.exit_code)`; ловит `KeyboardInterrupt` → код 130.
- `run_async(coro)` — `asyncio.run`, единственная точка перехода из sync-Typer в async-мир.
- `confirm_destructive` — при `assume_yes` ничего не делает; в TTY спрашивает подтверждение; в non-TTY без `--yes` бросает `typer.BadParameter` (exit 2).
- Группы команд регистрируются здесь же, чтобы `--help` показывал их все с самого начала (сами команды появляются в задачах 18–21; до этого достаточно зарегистрировать пустые `typer.Typer` с `help=`).

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_cli_core.py -v`
Expected: PASS

- [ ] **Step 5: Проверить руками**

Run: `uv run vk-ai --help && uv run vk-ai --version`
Expected: аккуратная справка и строка версии

- [ ] **Step 6: Commit**

```bash
git add src/vk_ai/cli.py src/vk_ai/__main__.py src/vk_ai/commands tests/unit/test_cli_core.py
git commit -m "Add CLI skeleton with global options"
```

---

### Task 18: Команды `vk-ai auth`

**Files:**
- Create: `src/vk_ai/commands/auth.py`
- Test: `tests/unit/test_cli_auth.py`

**Interfaces:**
- Consumes: `auth.manager.AuthManager`, `auth.oauth.run_login_flow`, `auth.direct.direct_login`, `_common`.
- Produces: `auth_app: typer.Typer` с командами `login`, `set-token`, `status`, `whoami`, `remove-token`, `profiles`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_cli_auth.py`:
```python
import json

from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()
TOKEN = "vk1.a." + "a" * 60


def env(tmp_path):  # noqa: ANN001, ANN201
    return {
        "VK_AI_CONFIG": str(tmp_path / "config.toml"),
        "VK_AI_NO_KEYRING": "1",
        "HOME": str(tmp_path),
        "XDG_DATA_HOME": str(tmp_path / "data"),
    }


def test_set_token_reads_from_stdin_prompt(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(app, ["auth", "set-token"], input=f"{TOKEN}\n", env=env(tmp_path))
    assert result.exit_code == 0
    assert TOKEN not in result.stdout


def test_set_token_refuses_a_token_on_the_command_line(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(app, ["auth", "set-token", TOKEN], env=env(tmp_path))
    assert result.exit_code == 2


def test_status_reports_presence_without_printing_the_token(tmp_path) -> None:  # noqa: ANN001
    e = env(tmp_path)
    runner.invoke(app, ["auth", "set-token"], input=f"{TOKEN}\n", env=e)
    result = runner.invoke(app, ["--json", "auth", "status"], env=e)
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["data"]["has_token"] is True
    assert TOKEN not in result.stdout


def test_status_without_a_token_is_not_an_error(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(app, ["--json", "auth", "status"], env=env(tmp_path))
    assert result.exit_code == 0
    assert json.loads(result.stdout)["data"]["has_token"] is False


def test_profiles_are_isolated(tmp_path) -> None:  # noqa: ANN001
    e = env(tmp_path)
    runner.invoke(app, ["--profile", "work", "auth", "set-token"], input="work-token\n", env=e)
    assert json.loads(runner.invoke(app, ["--json", "--profile", "work", "auth", "status"], env=e).stdout)["data"]["has_token"] is True
    assert json.loads(runner.invoke(app, ["--json", "--profile", "home", "auth", "status"], env=e).stdout)["data"]["has_token"] is False


def test_remove_token_clears_the_profile(tmp_path) -> None:  # noqa: ANN001
    e = env(tmp_path)
    runner.invoke(app, ["auth", "set-token"], input=f"{TOKEN}\n", env=e)
    assert runner.invoke(app, ["auth", "remove-token", "--yes"], env=e).exit_code == 0
    assert json.loads(runner.invoke(app, ["--json", "auth", "status"], env=e).stdout)["data"]["has_token"] is False


def test_login_requires_a_client_id(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(app, ["auth", "login"], env=env(tmp_path))
    assert result.exit_code in (2, 3)
    assert "client" in result.output.lower()
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_cli_auth.py -v`
Expected: FAIL

- [ ] **Step 3: Реализовать `commands/auth.py`**

- `set-token`: позиционных аргументов **нет** (лишний аргумент → exit 2). Значение читается `typer.prompt("VK access token", hide_input=True)`. Опция `--kind {user,community,service}` для пометки типа токена.
- `login`: опции `--client-id`, `--scope`, `--redirect-port`, `--no-browser`, `--timeout`, `--password`, `--username`, `--client-secret`. Без `--password` идёт VK ID OAuth; с ним — legacy direct grant. Отсутствие `client_id` → внятная ошибка с указанием, где его взять.
  - `TwoFactorRequired` → `typer.prompt("2FA code")` и повтор ровно один раз.
  - `CaptchaRequired` → напечатать `captcha_sid` и ссылку на изображение, выйти с кодом 3. Автоматического решения нет.
- `status`: `AuthManager.describe()` в рендерер. Отсутствие токена — **не** ошибка, exit 0.
- `whoami`: `users.get_current_user`; без токена — exit 3.
- `remove-token`: подтверждение в TTY, `--yes` снимает; `--revoke` дополнительно дёргает `VK_ID_REVOKE_URL`.
- `profiles`: перечисляет профили из конфига и хранилища с флагом наличия токена. Токены не печатаются.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_cli_auth.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/commands/auth.py tests/unit/test_cli_auth.py
git commit -m "Add auth commands"
```

---

### Task 19: Команда `vk-ai api call`

**Files:**
- Create: `src/vk_ai/commands/api.py`
- Test: `tests/unit/test_cli_api.py`

**Interfaces:**
- Consumes: `services.generic`, `api.params.parse_kv`, `_common`.
- Produces: `api_app: typer.Typer` с командой `call`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_cli_api.py`:
```python
import json

import httpx
import pytest
import respx
from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()
TOKEN = "vk1.a." + "i" * 60


def env(tmp_path):  # noqa: ANN001, ANN201
    return {"VK_AI_CONFIG": str(tmp_path / "c.toml"), "VK_AI_NO_KEYRING": "1", "VK_TOKEN": TOKEN}


@respx.mock
def test_param_pairs_are_sent(tmp_path) -> None:  # noqa: ANN001
    route = respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 1}]})
    )
    result = runner.invoke(
        app, ["--json", "api", "call", "users.get", "--param", "user_ids=1", "--param", "extended=true"],
        env=env(tmp_path),
    )
    assert result.exit_code == 0
    body = dict(httpx.QueryParams(route.calls.last.request.content.decode()))
    assert body["user_ids"] == "1"
    assert body["extended"] == "1"
    assert json.loads(result.stdout)["ok"] is True


@respx.mock
def test_params_json_is_accepted(tmp_path) -> None:  # noqa: ANN001
    route = respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": []})
    )
    result = runner.invoke(
        app,
        ["--json", "api", "call", "users.get", "--params-json", '{"user_ids":[1,2],"fields":["city"]}'],
        env=env(tmp_path),
    )
    assert result.exit_code == 0
    body = dict(httpx.QueryParams(route.calls.last.request.content.decode()))
    assert body["user_ids"] == "1,2"
    assert body["fields"] == "city"


@respx.mock
def test_params_stdin_is_accepted(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(return_value=httpx.Response(200, json={"response": []}))
    result = runner.invoke(
        app, ["--json", "api", "call", "users.get", "--params-stdin"], input='{"user_ids":[1]}', env=env(tmp_path)
    )
    assert result.exit_code == 0


def test_param_sources_are_mutually_exclusive(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(
        app, ["api", "call", "users.get", "--param", "a=1", "--params-json", "{}"], env=env(tmp_path)
    )
    assert result.exit_code == 2


@respx.mock
def test_raw_mode_returns_the_bare_vk_payload(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 1}]})
    )
    result = runner.invoke(app, ["--raw", "api", "call", "users.get", "--param", "user_ids=1"], env=env(tmp_path))
    assert json.loads(result.stdout) == [{"id": 1}]


@respx.mock
def test_vk_error_maps_to_exit_code_four(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/wall.post").mock(
        return_value=httpx.Response(200, json={"error": {"error_code": 7, "error_msg": "denied"}})
    )
    result = runner.invoke(
        app, ["--json", "api", "call", "wall.post", "--param", "owner_id=-1", "--yes"], env=env(tmp_path)
    )
    assert result.exit_code == 4
    assert json.loads(result.stdout)["error"]["code"] == 7


def test_invalid_method_name_is_a_usage_error(tmp_path) -> None:  # noqa: ANN001
    assert runner.invoke(app, ["api", "call", "../evil"], env=env(tmp_path)).exit_code == 2


def test_dry_run_sends_nothing_and_redacts(tmp_path) -> None:  # noqa: ANN001
    with respx.mock:
        route = respx.post("https://api.vk.com/method/users.get")
        result = runner.invoke(
            app, ["--json", "api", "call", "users.get", "--param", "user_ids=1", "--dry-run"], env=env(tmp_path)
        )
    assert result.exit_code == 0
    assert route.call_count == 0
    assert TOKEN not in result.stdout


def test_destructive_method_requires_yes_in_non_tty(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(app, ["api", "call", "wall.delete", "--param", "post_id=1"], env=env(tmp_path))
    assert result.exit_code == 2
    assert "--yes" in result.output
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_cli_api.py -v`
Expected: FAIL

- [ ] **Step 3: Реализовать `commands/api.py`**

- Сигнатура: `call(method: str, param: list[str] = [], params_json: str | None = None, params_stdin: bool = False, dry_run: bool = False, yes: bool = False)`.
- Ровно один источник параметров; два и больше → `typer.BadParameter` (exit 2).
- Невалидное имя метода → `typer.BadParameter` (exit 2), **до** любого сетевого обращения.
- Перед `DESTRUCTIVE`-методом (по реестру) — `confirm_destructive`.
- `--dry-run` печатает `{"method":…, "params": redact(params)}` и выходит с кодом 0.
- В режиме `raw` используется `call_method` (голая полезная нагрузка); в остальных — она же, обёрнутая рендерером.
- В `--help` вписать примеры из README, чтобы справка и документация не разъезжались.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_cli_api.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/commands/api.py tests/unit/test_cli_api.py
git commit -m "Add generic api call command"
```

---

### Task 20: Типизированные команды

**Files:**
- Create: `src/vk_ai/commands/users.py`, `friends.py`, `groups.py`, `wall.py`, `messages.py`, `photos.py`, `video.py`
- Test: `tests/unit/test_cli_typed.py`

**Interfaces:**
- Consumes: соответствующие модули `services/`, `_common`.
- Produces: `users_app`, `friends_app`, `groups_app`, `wall_app`, `messages_app`, `photos_app`, `video_app`.

Команды (UX зафиксирован — README будет ссылаться именно на него):

```
vk-ai users get <ids...> [--fields]        vk-ai users search <query>
vk-ai friends list [--user-id]             vk-ai friends mutual --source --target
vk-ai groups list [--user-id]              vk-ai groups get <ids...>
vk-ai groups search <query>                vk-ai groups members --group-id
vk-ai wall get --owner-id | --domain       vk-ai wall search --owner-id <query>
vk-ai wall post --owner-id --message       vk-ai wall delete --owner-id --post-id
vk-ai messages conversations               vk-ai messages history --peer-id
vk-ai messages send --peer-id --message    vk-ai photos albums [--owner-id]
vk-ai photos list --owner-id --album-id    vk-ai video list [--owner-id]
vk-ai video search <query>
```

Каждая читающая команда поддерживает `--limit`, `--offset`, `--all`, `--max-items`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_cli_typed.py`:
```python
import json

import httpx
import respx
from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()
TOKEN = "vk1.a." + "y" * 60


def env(tmp_path):  # noqa: ANN001, ANN201
    return {"VK_AI_CONFIG": str(tmp_path / "c.toml"), "VK_AI_NO_KEYRING": "1", "VK_TOKEN": TOKEN}


@respx.mock
def test_users_get_renders_json(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 1, "first_name": "Pavel"}]})
    )
    result = runner.invoke(app, ["--json", "users", "get", "1"], env=env(tmp_path))
    assert result.exit_code == 0
    assert json.loads(result.stdout)["data"][0]["first_name"] == "Pavel"


@respx.mock
def test_table_is_the_default_and_prints_values(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 1, "first_name": "Pavel"}]})
    )
    result = runner.invoke(app, ["users", "get", "1"], env=env(tmp_path))
    assert result.exit_code == 0
    assert "Pavel" in result.stdout


@respx.mock
def test_jsonl_emits_one_object_per_line(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/friends.get").mock(
        return_value=httpx.Response(200, json={"response": {"count": 2, "items": [{"id": 1}, {"id": 2}]}})
    )
    result = runner.invoke(app, ["--jsonl", "friends", "list"], env=env(tmp_path))
    lines = [line for line in result.stdout.strip().split("\n") if line]
    assert [json.loads(line)["id"] for line in lines] == [1, 2]


@respx.mock
def test_limit_is_forwarded_to_vk(tmp_path) -> None:  # noqa: ANN001
    route = respx.post("https://api.vk.com/method/friends.get").mock(
        return_value=httpx.Response(200, json={"response": {"count": 100, "items": [{"id": 1}]}})
    )
    runner.invoke(app, ["--json", "friends", "list", "--limit", "5"], env=env(tmp_path))
    assert dict(httpx.QueryParams(route.calls.last.request.content.decode()))["count"] == "5"


@respx.mock
def test_wall_post_is_write_not_destructive_so_it_needs_no_confirmation(tmp_path) -> None:  # noqa: ANN001
    route = respx.post("https://api.vk.com/method/wall.post").mock(
        return_value=httpx.Response(200, json={"response": {"post_id": 9}})
    )
    result = runner.invoke(app, ["--json", "wall", "post", "--owner-id", "-1", "--message", "hi"], env=env(tmp_path))
    assert result.exit_code == 0
    assert route.call_count == 1


@respx.mock
def test_wall_delete_is_blocked_without_yes(tmp_path) -> None:  # noqa: ANN001
    route = respx.post("https://api.vk.com/method/wall.delete")
    result = runner.invoke(app, ["wall", "delete", "--owner-id", "-1", "--post-id", "5"], env=env(tmp_path))
    assert result.exit_code == 2
    assert route.call_count == 0


@respx.mock
def test_messages_send_reports_the_message_id(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/messages.send").mock(
        return_value=httpx.Response(200, json={"response": 555})
    )
    result = runner.invoke(
        app, ["--json", "messages", "send", "--peer-id", "1", "--message", "hi", "--yes"], env=env(tmp_path)
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout)["data"]["message_id"] == 555


@respx.mock
def test_permission_error_carries_the_registry_hint(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/messages.getHistory").mock(
        return_value=httpx.Response(200, json={"error": {"error_code": 7, "error_msg": "denied"}})
    )
    result = runner.invoke(app, ["--json", "messages", "history", "--peer-id", "1"], env=env(tmp_path))
    assert result.exit_code == 4
    assert "community" in json.loads(result.stdout)["error"]["hint"].lower()
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_cli_typed.py -v`
Expected: FAIL

- [ ] **Step 3: Реализовать команды**

- Каждая команда — 10–20 строк: разбор опций, вызов сервиса, `renderer.emit(...)` с осмысленным набором колонок для `table`.
- `--all` без `--max-items` берёт значение из настроек; при усечении — `renderer.warn(...)` в stderr и `truncated: true` в JSON.
- В `--help` каждой команды указывать требуемый тип токена, если он ограничен (`messages` — community, `video search` — спецразрешение).
- Никакой бизнес-логики: всё, что сложнее передачи аргументов, живёт в `services/`.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_cli_typed.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/commands tests/unit/test_cli_typed.py
git commit -m "Add typed VK commands"
```

---

### Task 21: `vk-ai doctor`

**Files:**
- Create: `src/vk_ai/services/diagnostics.py`, `src/vk_ai/commands/doctor.py`
- Test: `tests/unit/test_doctor.py`

**Interfaces:**
- Consumes: `context.AppContext`, `auth.manager`, `services.users.get_current_user`.
- Produces: `CheckStatus` (`StrEnum`: `OK`, `WARN`, `FAIL`); `Check` (dataclass: `name`, `status`, `detail`, `hint`); `async run_diagnostics(ctx) -> list[Check]`; `doctor_command`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_doctor.py`:
```python
import json

import httpx
import respx
from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()
TOKEN = "vk1.a." + "h" * 60


def env(tmp_path, **extra: str):  # noqa: ANN001, ANN201
    return {"VK_AI_CONFIG": str(tmp_path / "c.toml"), "VK_AI_NO_KEYRING": "1", **extra}


@respx.mock
def test_doctor_json_is_machine_readable(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 42}]})
    )
    result = runner.invoke(app, ["doctor", "--json"], env=env(tmp_path, VK_TOKEN=TOKEN))
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    names = {c["name"] for c in payload["data"]["checks"]}
    assert {"python", "package", "config", "profile", "token", "keyring", "vk_connectivity",
            "token_validity", "api_version", "mcp_sdk"} <= names


@respx.mock
def test_doctor_never_prints_the_token(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 42}]})
    )
    result = runner.invoke(app, ["doctor", "--json"], env=env(tmp_path, VK_TOKEN=TOKEN))
    assert TOKEN not in result.stdout


def test_doctor_without_a_token_fails_but_still_reports(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(app, ["doctor", "--json"], env=env(tmp_path))
    assert result.exit_code == 3
    payload = json.loads(result.stdout)
    token_check = next(c for c in payload["data"]["checks"] if c["name"] == "token")
    assert token_check["status"] == "fail"
    assert token_check["hint"]


@respx.mock
def test_doctor_human_output_is_a_checklist(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(
        return_value=httpx.Response(200, json={"response": [{"id": 42}]})
    )
    result = runner.invoke(app, ["doctor"], env=env(tmp_path, VK_TOKEN=TOKEN))
    assert "python" in result.stdout.lower()
    assert result.exit_code == 0


@respx.mock
def test_network_failure_is_reported_not_raised(tmp_path) -> None:  # noqa: ANN001
    respx.post("https://api.vk.com/method/users.get").mock(side_effect=httpx.ConnectError("no route"))
    result = runner.invoke(app, ["doctor", "--json"], env=env(tmp_path, VK_TOKEN=TOKEN))
    payload = json.loads(result.stdout)
    check = next(c for c in payload["data"]["checks"] if c["name"] == "vk_connectivity")
    assert check["status"] == "fail"
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_doctor.py -v`
Expected: FAIL

- [ ] **Step 3: Реализовать диагностику**

Проверки, в этом порядке: `python`, `package`, `config`, `profile`, `keyring`, `token` (наличие, **без значения**), `token_expiry`, `storage_permissions` (для `FileStore` — 0600/0700), `vk_connectivity`, `token_validity` (`users.get`), `token_owner`, `api_version`, `mcp_sdk` (импорт `mcp` и его версия).

- Ни одна проверка не бросает исключение наружу: сбой становится `Check(status=FAIL)` с подсказкой.
- Проверки, требующие сети, пропускаются со статусом `WARN`, если токена нет вовсе.
- Exit 0, если нет ни одного `FAIL`; иначе 3.
- Каждый `FAIL` обязан нести `hint` с конкретным следующим действием.

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_doctor.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/services/diagnostics.py src/vk_ai/commands/doctor.py tests/unit/test_doctor.py
git commit -m "Add doctor diagnostics command"
```

---

### Task 22: MCP read-only политика

**Files:**
- Create: `src/vk_ai/mcp_server/__init__.py`, `src/vk_ai/mcp_server/policy.py`
- Test: `tests/unit/test_mcp_policy.py`

**Interfaces:**
- Consumes: `registry.lookup.lookup`, `registry.models.Access`, `exceptions.MCPPolicyError`.
- Produces: `Policy(allow_write: bool = False)` с `check(method: str) -> None` и `is_allowed(method: str) -> bool`; `describe_denial(method: str) -> str`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_mcp_policy.py`:
```python
import pytest

from vk_ai.exceptions import MCPPolicyError
from vk_ai.mcp_server.policy import Policy


def test_read_methods_pass_in_read_only_mode() -> None:
    policy = Policy()
    for method in ("users.get", "wall.get", "friends.get", "groups.search", "messages.getHistory"):
        policy.check(method)


def test_write_methods_are_blocked_in_read_only_mode() -> None:
    policy = Policy()
    for method in ("wall.post", "messages.send", "likes.add"):
        with pytest.raises(MCPPolicyError):
            policy.check(method)


def test_destructive_methods_are_blocked_in_read_only_mode() -> None:
    with pytest.raises(MCPPolicyError):
        Policy().check("wall.delete")


def test_unknown_methods_are_blocked_in_read_only_mode() -> None:
    with pytest.raises(MCPPolicyError, match="not in the known-method registry"):
        Policy().check("totally.unknown")


def test_get_shaped_unknown_method_is_still_blocked() -> None:
    # Never classify by name prefix - a heuristic here is a security hole.
    with pytest.raises(MCPPolicyError):
        Policy().check("secret.getEverything")


def test_allow_write_unlocks_writes() -> None:
    policy = Policy(allow_write=True)
    policy.check("wall.post")
    policy.check("messages.send")
    policy.check("wall.delete")


def test_unknown_method_is_allowed_only_with_allow_write() -> None:
    Policy(allow_write=True).check("totally.unknown")


def test_denial_message_names_the_flag() -> None:
    with pytest.raises(MCPPolicyError) as excinfo:
        Policy().check("wall.post")
    assert "--allow-write" in str(excinfo.value)
    assert "wall.post" in str(excinfo.value)


def test_is_allowed_mirrors_check() -> None:
    assert Policy().is_allowed("users.get") is True
    assert Policy().is_allowed("wall.post") is False
    assert Policy(allow_write=True).is_allowed("wall.post") is True
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_mcp_policy.py -v`
Expected: FAIL

- [ ] **Step 3: Реализовать `policy.py`**

```python
"""Read-only enforcement for the MCP server.

Default-deny: a method absent from the registry is treated as a write, never as a read.
Classifying by name prefix would be a security hole and is deliberately not done.
"""

from __future__ import annotations

from dataclasses import dataclass

from vk_ai.exceptions import MCPPolicyError
from vk_ai.registry.lookup import lookup
from vk_ai.registry.models import Access


@dataclass(frozen=True, slots=True)
class Policy:
    allow_write: bool = False

    def is_allowed(self, method: str) -> bool:
        if self.allow_write:
            return True
        info = lookup(method)
        return info is not None and info.access is Access.READ

    def check(self, method: str) -> None:
        if self.is_allowed(method):
            return
        raise MCPPolicyError(describe_denial(method))


def describe_denial(method: str) -> str:
    info = lookup(method)
    if info is None:
        return (
            f"Method '{method}' is not in the known-method registry, so it is treated as a write "
            f"operation. This server runs read-only; restart it with --allow-write to permit it."
        )
    return (
        f"Method '{method}' is a {info.access.value} operation. This server runs read-only; "
        f"restart it with --allow-write to permit it."
    )
```

- [ ] **Step 4: Прогнать тесты**

Run: `uv run pytest tests/unit/test_mcp_policy.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/mcp_server tests/unit/test_mcp_policy.py
git commit -m "Add MCP read-only policy"
```

---

### Task 23: MCP-схемы и инструменты

**Files:**
- Create: `src/vk_ai/mcp_server/schemas.py`, `src/vk_ai/mcp_server/tools/__init__.py`, `tools/api.py`, `tools/meta.py`, `tools/users.py`, `tools/friends.py`, `tools/groups.py`, `tools/wall.py`, `tools/messages.py`, `tools/photos.py`, `tools/video.py`
- Test: `tests/unit/test_mcp_tools.py`

**Interfaces:**
- Consumes: `services/*`, `policy.Policy`, `context.AppContext`, `mcp.types.ToolAnnotations`, `mcp.server.mcpserver.exceptions.ToolError`.
- Produces: схемы `UserSummary`, `GroupSummary`, `PostSummary`, `MessageSummary`, `PhotoSummary`, `VideoSummary`, `ItemsResult` (generic-обёртка с `items`, `count`, `truncated`), `ApiCallResult`, `MethodHelp`; `register_all(mcp, ctx, policy) -> None`.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_mcp_tools.py`:
```python
import httpx
import pytest
import respx

from vk_ai.config import load_settings
from vk_ai.context import build_context
from vk_ai.mcp_server.policy import Policy
from vk_ai.mcp_server.server import build_server

TOKEN = "vk1.a." + "m" * 60

READ_ONLY_TOOLS = {
    "vk_get_current_user", "vk_users_get", "vk_users_search", "vk_friends_get",
    "vk_groups_get", "vk_groups_search", "vk_wall_get", "vk_messages_get_history",
    "vk_photos_get", "vk_video_search", "vk_api_call", "vk_api_method_help",
}
WRITE_TOOLS = {"vk_wall_post", "vk_messages_send"}


def make_server(tmp_path, *, allow_write: bool = False):  # noqa: ANN001, ANN201
    settings = load_settings(cli={}, env={}, config_path=tmp_path / "c.toml")
    ctx = build_context(settings=settings, env={"VK_TOKEN": TOKEN, "VK_AI_NO_KEYRING": "1"})
    return build_server(ctx, policy=Policy(allow_write=allow_write))


async def tool_names(server) -> set[str]:  # noqa: ANN001
    return {tool.name for tool in await server.list_tools()}


async def test_read_only_server_exposes_only_read_tools(tmp_path) -> None:  # noqa: ANN001
    names = await tool_names(make_server(tmp_path))
    assert READ_ONLY_TOOLS <= names
    assert not (WRITE_TOOLS & names)


async def test_allow_write_adds_the_write_tools(tmp_path) -> None:  # noqa: ANN001
    names = await tool_names(make_server(tmp_path, allow_write=True))
    assert WRITE_TOOLS <= names


async def test_tool_count_stays_small(tmp_path) -> None:  # noqa: ANN001
    # Hundreds of tools would wreck discoverability; the design caps this deliberately.
    assert len(await tool_names(make_server(tmp_path, allow_write=True))) <= 16


async def test_read_tools_are_annotated_read_only(tmp_path) -> None:  # noqa: ANN001
    for tool in await make_server(tmp_path).list_tools():
        if tool.name in {"vk_users_get", "vk_wall_get", "vk_friends_get"}:
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True


async def test_method_help_is_not_open_world(tmp_path) -> None:  # noqa: ANN001
    tool = next(t for t in await make_server(tmp_path).list_tools() if t.name == "vk_api_method_help")
    assert tool.annotations is not None
    assert tool.annotations.open_world_hint is False


async def test_every_tool_has_a_description(tmp_path) -> None:  # noqa: ANN001
    for tool in await make_server(tmp_path, allow_write=True).list_tools():
        assert tool.description
        assert len(tool.description) > 20


async def test_messages_send_is_marked_idempotent(tmp_path) -> None:  # noqa: ANN001
    tool = next(t for t in await make_server(tmp_path, allow_write=True).list_tools() if t.name == "vk_messages_send")
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is False
    assert tool.annotations.idempotent_hint is True  # VK deduplicates by random_id
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_mcp_tools.py -v`
Expected: FAIL — `build_server` ещё нет (появится в Task 24; тесты этой задачи станут зелёными вместе с ней)

- [ ] **Step 3: Реализовать `schemas.py`**

- `ItemsResult[T]` — generic Pydantic-модель: `items: list[T]`, `count: int | None = None`, `truncated: bool = False`.
- Summary-модели держать узкими: только то, что полезно агенту. `UserSummary`: `id`, `first_name`, `last_name`, `screen_name`, `city`, `photo`. `PostSummary`: `id`, `owner_id`, `date`, `text` (обрезанный до 1000 символов), `likes`, `reposts`, `url`. Аналогично остальные.
- Возвращаемая аннотация каждого tool — одна из этих моделей: именно она становится output schema, `structured_content` появится сам.

- [ ] **Step 4: Реализовать инструменты**

- Один модуль на область VK. Каждый tool: 10–20 строк, вызов сервиса, сборка summary-модели.
- Каждый вызов идёт через общую обёртку, которая: применяет `policy.check(vk_method)`, ловит `VKAIError` и превращает в `ToolError` с безопасным текстом, обрезает коллекции по `max_items` (по умолчанию 50, потолок 200) и честно выставляет `truncated`.
- Аннотации: read-tools — `ToolAnnotations(read_only_hint=True, open_world_hint=True)`; `vk_api_method_help` — `read_only_hint=True, open_world_hint=False` (локальный реестр, сети нет); `vk_wall_post` — `read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True`; `vk_messages_send` — то же, но `idempotent_hint=True`; `vk_wall_delete` не регистрируется вовсе (destructive-операции в v0.1.0 доступны только через `vk_api_call` с `--allow-write`).
- `vk_api_call(method: str, params: dict[str, Any] | None = None) -> ApiCallResult` — обязательно проходит `policy.check(method)` **до** обращения к сети.
- `vk_api_method_help(query: str) -> list[MethodHelp]` — работает только по локальному реестру, в сеть не ходит, ничего не выдумывает: неизвестный метод → пустой список с пояснением.
- Docstring каждого tool — это описание, которое читает модель. Писать по делу: что делает, что возвращает, какое ограничение по токену. Без украшений.

- [ ] **Step 5: Прогнать тесты (вместе с Task 24)**

Run: `uv run pytest tests/unit/test_mcp_tools.py -v`
Expected: PASS после Task 24

- [ ] **Step 6: Commit**

```bash
git add src/vk_ai/mcp_server tests/unit/test_mcp_tools.py
git commit -m "Add MCP tool schemas and handlers"
```

---

### Task 24: Сборка MCP-сервера и транспорты

**Files:**
- Create: `src/vk_ai/mcp_server/server.py`, `src/vk_ai/commands/mcp.py`
- Test: `tests/unit/test_mcp_server.py`

**Interfaces:**
- Consumes: `mcp.server.MCPServer`, `mcp.server.transport_security.TransportSecuritySettings`, `policy.Policy`, `tools.register_all`.
- Produces: `build_server(ctx, *, policy) -> MCPServer`; `run_server(ctx, *, policy, transport, host, port, path, allow_remote, bearer_token) -> None`; `mcp_app: typer.Typer` с командой `serve` и поведением по умолчанию.

- [ ] **Step 1: Написать падающие тесты**

`tests/unit/test_mcp_server.py`:
```python
from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()
TOKEN = "vk1.a." + "v" * 60


def env(tmp_path):  # noqa: ANN001, ANN201
    return {"VK_AI_CONFIG": str(tmp_path / "c.toml"), "VK_AI_NO_KEYRING": "1", "VK_TOKEN": TOKEN}


def test_mcp_help_documents_the_flags(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(app, ["mcp", "--help"], env=env(tmp_path))
    assert result.exit_code == 0
    for flag in ("--transport", "--allow-write", "--host", "--port"):
        assert flag in result.stdout


def test_non_loopback_bind_is_refused_without_allow_remote(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(
        app, ["mcp", "serve", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8765"],
        env=env(tmp_path),
    )
    assert result.exit_code == 2
    assert "--allow-remote" in result.output


def test_allow_remote_requires_a_bearer_secret(tmp_path) -> None:  # noqa: ANN001
    result = runner.invoke(
        app,
        ["mcp", "serve", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8765", "--allow-remote"],
        env=env(tmp_path),
    )
    assert result.exit_code == 2
    assert "VK_AI_MCP_TOKEN" in result.output


def test_unknown_transport_is_a_usage_error(tmp_path) -> None:  # noqa: ANN001
    assert runner.invoke(app, ["mcp", "serve", "--transport", "carrier-pigeon"], env=env(tmp_path)).exit_code == 2


def test_loopback_http_needs_no_extra_flags(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    called: dict[str, object] = {}
    monkeypatch.setattr("vk_ai.mcp_server.server._run_transport", lambda **kw: called.update(kw))
    result = runner.invoke(
        app, ["mcp", "serve", "--transport", "streamable-http", "--port", "8765"], env=env(tmp_path)
    )
    assert result.exit_code == 0
    assert called["host"] == "127.0.0.1"
    assert called["transport"] == "streamable-http"


def test_default_mode_is_stdio_and_read_only(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    called: dict[str, object] = {}
    monkeypatch.setattr("vk_ai.mcp_server.server._run_transport", lambda **kw: called.update(kw))
    result = runner.invoke(app, ["mcp"], env=env(tmp_path))
    assert result.exit_code == 0
    assert called["transport"] == "stdio"
    assert called["policy"].allow_write is False  # type: ignore[union-attr]


def test_allow_write_is_opt_in(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    called: dict[str, object] = {}
    monkeypatch.setattr("vk_ai.mcp_server.server._run_transport", lambda **kw: called.update(kw))
    runner.invoke(app, ["mcp", "--allow-write"], env=env(tmp_path))
    assert called["policy"].allow_write is True  # type: ignore[union-attr]
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_mcp_server.py -v`
Expected: FAIL

- [ ] **Step 3: Реализовать `server.py`**

```python
from mcp.server import MCPServer

def build_server(ctx: AppContext, *, policy: Policy) -> MCPServer:
    mcp = MCPServer(
        "VK AI",
        instructions=(
            "Tools for the VK (VKontakte) API. Read-only unless the server was started "
            "with --allow-write. Use vk_api_method_help to discover methods, and vk_api_call "
            "for any method without a dedicated tool."
        ),
    )
    register_all(mcp, ctx, policy)
    return mcp
```

Требования к `run_server`:
- `stdio`: `mcp.run()`. **В stdout не пишется ничего** — он является транспортом. Логи в stderr настраиваются **после** конструирования `MCPServer`, потому что его `log_level` вызывает `logging.basicConfig()` и перенастраивает root-логгер.
- `streamable-http`: `mcp.run(transport="streamable-http", host=…, port=…, streamable_http_path=path)`.
- Host не из `{127.0.0.1, localhost, ::1}` без `--allow-remote` → `typer.BadParameter` (exit 2) с текстом, называющим флаг.
- `--allow-remote` без `VK_AI_MCP_TOKEN` → `typer.BadParameter` (exit 2) с текстом, называющим переменную.
- При `--allow-remote`: подставить `TransportSecuritySettings(allowed_hosts=[f"{host}:{port}", f"{host}:*"], allowed_origins=[...])`, навесить ASGI-middleware, сверяющий `Authorization: Bearer` через `hmac.compare_digest`, и напечатать в stderr предупреждение о рисках.
- `_run_transport(**kwargs)` — отдельная функция-шов; тесты подменяют именно её, чтобы не поднимать настоящий сервер.

`commands/mcp.py`: `mcp_app` с командой `serve` и `callback(invoke_without_command=True)`, который при отсутствии подкоманды выполняет `serve` со значениями по умолчанию — так `vk-ai mcp` и `vk-ai mcp serve --transport stdio` эквивалентны.

- [ ] **Step 4: Прогнать тесты MCP**

Run: `uv run pytest tests/unit/test_mcp_server.py tests/unit/test_mcp_tools.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/vk_ai/mcp_server/server.py src/vk_ai/commands/mcp.py tests/unit/test_mcp_server.py
git commit -m "Add MCP server transports and CLI entry"
```

---

### Task 25: End-to-end проверка настоящим MCP-клиентом

**Files:**
- Create: `tests/integration/test_mcp_e2e.py`
- Test: он же

**Interfaces:**
- Consumes: `mcp.Client`, `build_server`.
- Produces: ничего для рантайма — это гарантия, что сервер действительно говорит по протоколу.

Проверка Python-функций напрямую **не считается** проверкой MCP-сервера. Здесь поднимается настоящий сервер и подключается настоящий клиент из SDK.

- [ ] **Step 1: Написать e2e-тест**

`tests/integration/test_mcp_e2e.py`:
```python
"""End-to-end check over the real MCP protocol.

Marked as unit-runnable on purpose: it uses a mocked VK transport and never
touches the network, so CI runs it. Only VK-hitting tests carry the
`integration` marker.
"""

import httpx
import pytest

from mcp import Client

from vk_ai.config import load_settings
from vk_ai.context import build_context
from vk_ai.mcp_server.policy import Policy
from vk_ai.mcp_server.server import build_server

TOKEN = "vk1.a." + "e" * 60


def vk_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users.get"):
            return httpx.Response(200, json={"response": [{"id": 1, "first_name": "Pavel", "last_name": "D"}]})
        return httpx.Response(200, json={"response": {"count": 0, "items": []}})

    return httpx.MockTransport(handler)


def server(tmp_path, *, allow_write: bool = False):  # noqa: ANN001, ANN201
    settings = load_settings(cli={}, env={}, config_path=tmp_path / "c.toml")
    ctx = build_context(
        settings=settings,
        env={"VK_TOKEN": TOKEN, "VK_AI_NO_KEYRING": "1"},
        transport=vk_transport(),
    )
    return build_server(ctx, policy=Policy(allow_write=allow_write))


async def test_client_can_initialise_and_list_tools(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path)) as client:
        tools = await client.list_tools()
    names = {t.name for t in tools}
    assert "vk_users_get" in names
    assert "vk_api_call" in names


async def test_typed_tool_returns_structured_content(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path)) as client:
        result = await client.call_tool("vk_users_get", {"user_ids": ["1"]})
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["items"][0]["first_name"] == "Pavel"


async def test_generic_tool_works_for_a_read_method(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path)) as client:
        result = await client.call_tool("vk_api_call", {"method": "users.get", "params": {"user_ids": [1]}})
    assert result.is_error is False


async def test_write_method_is_refused_in_read_only_mode(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path)) as client:
        result = await client.call_tool(
            "vk_api_call", {"method": "wall.post", "params": {"owner_id": -1, "message": "hi"}}
        )
    assert result.is_error is True
    assert "--allow-write" in str(result.content)


async def test_unknown_method_is_refused_in_read_only_mode(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path)) as client:
        result = await client.call_tool("vk_api_call", {"method": "mystery.doThing", "params": {}})
    assert result.is_error is True


async def test_write_method_is_permitted_with_allow_write(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path, allow_write=True)) as client:
        result = await client.call_tool(
            "vk_api_call", {"method": "wall.post", "params": {"owner_id": -1, "message": "hi"}}
        )
    assert result.is_error is False


async def test_method_help_never_invents_methods(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path)) as client:
        result = await client.call_tool("vk_api_method_help", {"query": "definitely-not-a-vk-method"})
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content.get("items") == []


async def test_token_never_reaches_the_client(tmp_path) -> None:  # noqa: ANN001
    async with Client(server(tmp_path)) as client:
        tools = await client.list_tools()
        result = await client.call_tool("vk_users_get", {"user_ids": ["1"]})
    assert TOKEN not in str(tools)
    assert TOKEN not in str(result.content) + str(result.structured_content)
```

- [ ] **Step 2: Запустить и чинить, пока не зелёный**

Run: `uv run pytest tests/integration/test_mcp_e2e.py -v`
Expected: PASS. Если `Client(...)` не принимает объект сервера напрямую — свериться с https://py.sdk.modelcontextprotocol.io/client/ и использовать актуальный способ подключения in-memory или через stdio-подпроцесс. **Не подменять e2e вызовом Python-функций напрямую** — это обошло бы весь смысл проверки.

- [ ] **Step 3: Добавить opt-in тесты против настоящего VK**

Спека, раздел 16.2: такие тесты существуют, но по умолчанию не запускаются и настоящего токена в CI не требуют.

`tests/integration/test_live_vk.py`:
```python
"""Opt-in checks against the real VK API.

Excluded by default via `addopts = "-m 'not integration'"`. Run them deliberately:
    VK_TOKEN=... uv run pytest -m integration
CI never runs these and never needs a real token.
"""

import os

import pytest

from vk_ai.api.client import VKClient
from vk_ai.services import users

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("VK_TOKEN"), reason="VK_TOKEN is not set"),
]


async def live_token() -> str:
    return os.environ["VK_TOKEN"]


async def test_server_time_is_reachable() -> None:
    async with VKClient(live_token) as client:
        assert await client.call("utils.getServerTime") > 0


async def test_current_user_resolves() -> None:
    async with VKClient(live_token) as client:
        me = await users.get_current_user(client)
    assert me.id > 0
```

- [ ] **Step 4: Убедиться, что они пропускаются по умолчанию**

Run: `uv run pytest tests/integration -v`
Expected: `test_mcp_e2e.py` проходит, `test_live_vk.py` — deselected (маркер `integration` исключён через `addopts`). Повторный прогон с `-m integration` без `VK_TOKEN` даёт skip, а не ошибку.

- [ ] **Step 5: Commit**

```bash
git add tests/integration
git commit -m "Add MCP end-to-end protocol test"
```

---

### Task 26: Docker, CI и release workflow

**Files:**
- Create: `Dockerfile`, `.dockerignore`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`

**Interfaces:**
- Consumes: собранный пакет.
- Produces: воспроизводимый образ и автоматизацию.

- [ ] **Step 1: Написать `Dockerfile`**

Требования: multi-stage; база `python:3.14-slim`; установка строго по `uv.lock` (`uv sync --frozen --no-dev`); non-root пользователь (uid/gid 1000), `USER` до `ENTRYPOINT`; в образе нет ни одного токена; `ENTRYPOINT ["vk-ai"]`; `CMD ["mcp","serve","--transport","streamable-http","--host","0.0.0.0","--port","8765"]`. Рядом в комментарии — что `0.0.0.0` внутри контейнера требует `--allow-remote` и `VK_AI_MCP_TOKEN` и предполагает обратный прокси.

`.dockerignore`: `.git`, `tests`, `docs`, `.venv`, `__pycache__`, `dist`, `build`, `*.egg-info`, `.mypy_cache`, `.ruff_cache`, `.pytest_cache`.

- [ ] **Step 2: Собрать образ и проверить, что он работает**

Run:
```bash
docker build -t vk-ai-cli-mcp:dev .
docker run --rm vk-ai-cli-mcp:dev --version
docker run --rm vk-ai-cli-mcp:dev doctor --json || true
docker run --rm --entrypoint id vk-ai-cli-mcp:dev
```
Expected: печатается версия; `id` показывает **не** root.

- [ ] **Step 3: Написать `ci.yml`**

Триггеры `push` в `main` и `pull_request`. Матрица `python-version: ["3.12", "3.13", "3.14"]` на `ubuntu-latest`. Шаги: `actions/checkout` → `astral-sh/setup-uv` с `enable-cache: true` → `uv sync --all-extras --dev` → `uv run ruff check .` → `uv run ruff format --check .` → `uv run mypy src` → `uv run pytest --cov=vk_ai --cov-report=term-missing` → `uv build`.

В `env` задания — `VK_AI_NO_KEYRING: "1"` (в CI нет D-Bus). Настоящий `VK_TOKEN` не требуется и не используется.

- [ ] **Step 4: Написать `release.yml`**

Триггер `push` по тегам `v*`. Job `build`: те же проверки + `uv build` + `actions/upload-artifact`. Job `publish`: `needs: build`, `permissions: id-token: write`, `environment: pypi`, шаг `pypa/gh-action-pypi-publish` **без токена** — через Trusted Publishing (OIDC). Секретов PyPI в репозитории нет.

- [ ] **Step 5: Проверить синтаксис workflow локально**

Run: `python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in ('.github/workflows/ci.yml','.github/workflows/release.yml')]; print('ok')"`
Expected: `ok`

- [ ] **Step 6: Commit**

```bash
git add Dockerfile .dockerignore .github
git commit -m "Add Docker image and GitHub Actions"
```

---

### Task 27: Документация

**Files:**
- Create: `README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, `LICENSE`, `CLAUDE.md`, `docs/architecture.md`, `docs/cli.md`, `docs/mcp.md`, `docs/security.md`, `docs/vk-limitations.md`
- Test: `tests/unit/test_docs_match_cli.py`

**Interfaces:**
- Consumes: готовый CLI — источник истины для примеров.
- Produces: документация, которая не расходится с кодом.

- [ ] **Step 1: Написать тест, который ловит расхождение README и CLI**

`tests/unit/test_docs_match_cli.py`:
```python
import re
from pathlib import Path

from typer.testing import CliRunner

from vk_ai.cli import app

runner = CliRunner()
COMMAND_RE = re.compile(r"^\s*vk-ai\s+([a-z-]+)(?:\s+([a-z-]+))?", re.MULTILINE)


def documented_commands() -> set[tuple[str, ...]]:
    text = Path("README.md").read_text()
    found: set[tuple[str, ...]] = set()
    for group, sub in COMMAND_RE.findall(text):
        if group.startswith("-"):
            continue
        found.add((group, sub) if sub and not sub.startswith("-") else (group,))
    return found


def test_every_readme_command_exists() -> None:
    for command in sorted(documented_commands()):
        result = runner.invoke(app, [*command, "--help"])
        assert result.exit_code == 0, f"README documents `vk-ai {' '.join(command)}` but the CLI rejects it"


def test_readme_covers_the_seo_headings() -> None:
    text = Path("README.md").read_text()
    assert text.startswith("# VK AI CLI — VKontakte API CLI & MCP Server")
    for heading in (
        "## Features", "## Installation", "## Quick start", "## Authentication",
        "## Generic VK API calls", "## MCP server", "## Claude Code", "## OpenAI Codex",
        "## Cursor", "## MCP tools", "## Read-only mode and write access", "## Profiles",
        "## Configuration", "## Environment variables", "## VK API limitations",
        "## Security", "## Development", "## Testing", "## Contributing", "## License",
    ):
        assert heading in text, f"README is missing {heading}"


def test_readme_contains_no_real_looking_token() -> None:
    text = Path("README.md").read_text()
    assert not re.search(r"vk1\.a\.[A-Za-z0-9_-]{20,}", text)


def test_security_policy_forbids_posting_tokens() -> None:
    text = Path("SECURITY.md").read_text().lower()
    assert "never" in text and "token" in text and "issue" in text
```

- [ ] **Step 2: Запустить — должно упасть**

Run: `uv run pytest tests/unit/test_docs_match_cli.py -v`
Expected: FAIL — README отсутствует

- [ ] **Step 3: Написать `README.md`**

Английский. H1: `# VK AI CLI — VKontakte API CLI & MCP Server`. Вводный абзац примерно такого смысла (переписать своими словами, не копировать дословно):

> VK AI CLI is a command-line interface and MCP server for the VK (VKontakte) API. It lets developers, shell scripts, AI agents, Claude Code, OpenAI Codex, Cursor and any other Model Context Protocol client work with VK from the terminal or over MCP.

Разделы — ровно те, что проверяет тест. Ключевые фразы (`VK CLI`, `VK MCP Server`, `VKontakte API CLI`, `VK API MCP`, `Claude Code VK`, `Codex VK`, `Cursor VK`, `VK AI agent`) вплетаются в H1, вступление, заголовки и описания возможностей естественным текстом. **Отдельного блока-простыни из keywords быть не должно.**

Примеры — только реально работающие:

```bash
pipx install vk-ai-cli-mcp        # or: uv tool install vk-ai-cli-mcp
uvx --from vk-ai-cli-mcp vk-ai --help   # run without installing

vk-ai auth login --client-id <your VK ID app id>
vk-ai auth set-token
vk-ai auth whoami

vk-ai users get 1
vk-ai api call users.get --params-json '{"user_ids":[1],"fields":["photo_200","city"]}'
vk-ai api call wall.get --param owner_id=-1 --param count=10 --json
vk-ai users get 1 --json | jq .

vk-ai mcp
vk-ai mcp --allow-write
```

Настройка клиентов — с указанием, что формат меняется, и со ссылкой на официальную документацию:

```bash
# Claude Code
claude mcp add --transport stdio vk-ai -- vk-ai mcp
```

```toml
# OpenAI Codex - ~/.codex/config.toml
[mcp_servers.vk-ai]
command = "vk-ai"
args = ["mcp"]
```

```json
// Cursor - ~/.cursor/mcp.json or .cursor/mcp.json
{"mcpServers": {"vk-ai": {"command": "vk-ai", "args": ["mcp"]}}}
```

Раздел `## VK API limitations` — честная таблица из раздела 15 спеки: `messages` только на community-токене, `video` по спецразрешению, user-токен живёт час, direct grant рассчитан на официальные клиенты VK, captcha не обходится.

- [ ] **Step 4: Написать остальные документы**

- `LICENSE` — MIT, год 2026, правообладатель — владелец репозитория.
- `SECURITY.md` — где лежат токены (keyring, fallback-файл 0600), риски `VK_TOKEN` в окружении и в истории команд, read-only по умолчанию в MCP, риски удалённого MCP и требование bearer-secret, redaction в логах, порядок сообщения об уязвимости. **Прямо написать: не публиковать access-токены в GitHub Issues.**
- `CONTRIBUTING.md` — только реально работающие команды: `git clone`, `uv sync --all-extras --dev`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format .`, `uv run mypy src`.
- `CHANGELOG.md` — Keep a Changelog, запись `## [0.1.0] - 2026-08-26`.
- `CLAUDE.md` — инварианты: CLI и MCP делят один service layer; токены не логируются никогда; generic API — ключевая возможность, а не довесок; MCP read-only по умолчанию; typed-обёртки соответствуют официальному VK API и не выдумываются; новый метод сначала попадает в `registry` и `services`, только потом в CLI и MCP; весь внешний I/O асинхронный; машинный stdout не загрязняется логами; документация обязана соответствовать фактическому CLI; новые возможности приходят с тестами.
- `docs/architecture.md` — слои и правила границ.
- `docs/cli.md` — все команды, глобальные опции, коды выхода, порядок приоритетов конфигурации.
- `docs/mcp.md` — список инструментов, аннотации, политика read-only, транспорты, настройка клиентов.
- `docs/security.md` — развёрнутая версия `SECURITY.md`.
- `docs/vk-limitations.md` — подробно про токены, scopes и то, что из этого следует.

- [ ] **Step 5: Прогнать тесты документации**

Run: `uv run pytest tests/unit/test_docs_match_cli.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add README.md CHANGELOG.md CONTRIBUTING.md SECURITY.md LICENSE CLAUDE.md docs tests/unit/test_docs_match_cli.py
git commit -m "Add documentation"
```

---

### Task 28: Финальная валидация и ревью

**Files:**
- Modify: всё, что найдено дефектным

- [ ] **Step 1: Прогнать полный конвейер**

Run:
```bash
uv sync --all-extras --dev
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=vk_ai --cov-report=term-missing
uv build
```
Expected: всё зелёное; покрытие `api/`, `auth/`, `config`, `output`, `redaction`, `registry`, `mcp_server/policy` — не ниже 85 %.

- [ ] **Step 2: Проверить CLI руками**

Run:
```bash
uv run vk-ai --help
uv run vk-ai --version
uv run vk-ai auth --help
uv run vk-ai api --help
uv run vk-ai mcp --help
uv run vk-ai doctor --help
uv run vk-ai doctor --json | python3 -m json.tool > /dev/null && echo "doctor json ok"
```
Expected: всё отрабатывает; `doctor --json` даёт валидный JSON.

- [ ] **Step 3: Проверить поведение без токена**

Run:
```bash
env -u VK_TOKEN VK_AI_NO_KEYRING=1 uv run vk-ai --json users get 1; echo "exit=$?"
```
Expected: `exit=3`, в stdout — конверт `{"ok": false, ...}`, никакого токена нигде.

- [ ] **Step 4: Финальная проверка на утечку секретов**

Run:
```bash
grep -rInE 'vk1\.a\.[A-Za-z0-9_-]{20,}' --include='*.py' --include='*.md' --include='*.toml' --include='*.yml' . | grep -v tests/ || echo "no real tokens outside tests"
grep -rIn 'access_token' --include='*.py' src/ | grep -i 'log\|print' || echo "no token logging"
```
Expected: обе проверки чистые.

- [ ] **Step 5: Самостоятельное ревью кода**

Пройтись по списку и починить найденное:
- дублирование логики между CLI и MCP — его быть не должно, оба зовут `services/`;
- синхронные вызовы внутри async-путей (`time.sleep`, синхронные HTTP, блокирующий файловый I/O в горячем пути);
- секреты в логах и сообщениях об ошибках;
- небезопасное поведение generic-вызова (проверить, что имя метода валидируется до сборки URL);
- повторы write-запросов без основания;
- слишком большие MCP-ответы;
- вялые описания инструментов, из которых модели неясно, что делает tool;
- расхождения между README и фактическим CLI;
- отсутствующие тесты на новые ветки;
- лишние зависимости в `pyproject.toml`;
- циклические импорты (`python3 -c "import vk_ai.cli, vk_ai.mcp_server.server"`);
- слабая типизация и накопившиеся `type: ignore`;
- `TODO` в продакшн-коде вместо реализации: `grep -rn "TODO\|FIXME" src/` должен быть пуст.

- [ ] **Step 6: Повторно прогнать конвейер**

Run: `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest && uv build`
Expected: всё зелёное

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "Polish after full review"
```

---

## Что владельцу репозитория нужно настроить вручную

Ни один из этих шагов исполнителю плана не доступен — это внешние настройки.

1. **PyPI Trusted Publishing.** На pypi.org → Publishing → добавить pending publisher: имя проекта `vk-ai-cli-mcp`, владелец `stufently`, репозиторий `vk-ai-cli-mcp`, workflow `release.yml`, environment `pypi`.
2. **GitHub Environment `pypi`** в настройках репозитория; при желании — с required reviewers.
3. **VK ID приложение** для `vk-ai auth login`: создать в кабинете VK ID, получить `client_id`, прописать redirect URI `http://127.0.0.1:8767/callback` (тот же порт, что в конфиге), запросить нужные scopes.
4. **GitHub description и topics** — см. финальный отчёт.
5. Если нужен `--password`-вход: свои `client_id`/`client_secret`. Значения официальных клиентов VK в проект не попадают.
