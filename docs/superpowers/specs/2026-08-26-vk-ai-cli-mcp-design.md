# vk-ai-cli-mcp — дизайн-спецификация

- **Дата:** 2026-08-26
- **Статус:** заменена browser-first спецификацией, не реализовывать
- **Актуальная спецификация:**
  [`2026-08-26-vk-browser-account-automation-design.md`](2026-08-26-vk-browser-account-automation-design.md)
- **Исполнитель реализации:** OpenAI Codex
- **Язык спеки:** русский. Язык кода, README, `docs/`, коммитов, docstrings — **английский**.

---

## 1. Цель

Один инструмент для работы с VK (VKontakte) API, одинаково пригодный для человека в терминале,
shell-скриптов, AI-агентов и MCP-клиентов (Claude Code, OpenAI Codex, Cursor).

- Репозиторий и PyPI-пакет: `vk-ai-cli-mcp`
- Основная команда: `vk-ai`, алиас `vk-ai-cli-mcp`
- Display name: **VK AI CLI — VKontakte API CLI & MCP Server**
- Первая версия: `0.1.0` (SemVer)
- Лицензия: MIT (в репозитории лицензии нет — создаём)

**Главный архитектурный принцип:** CLI и MCP не имеют собственных реализаций VK API. Оба — тонкие
адаптеры над общим service layer, который работает через единственный `VKClient`.

## 2. Не-цели

- Не покрываем весь VK API типизированными моделями — только высокоуровневые операции; остальное
  живёт через generic `api call`.
- Не реализуем обход captcha и не подключаем captcha-solving сервисы.
- Не собираем телеметрию и аналитику — ни opt-in, ни opt-out. Их нет.
- Не кэшируем ответы VK и не сохраняем персональные данные без явного запроса пользователя.
- Не строим DI-фреймворк и не заводим глобальный singleton клиента.
- Не поддерживаем sync-версию HTTP-ядра.

---

## 3. Проверенные факты (research от 2026-08-26)

Всё ниже проверено по официальным источникам в день написания спеки. **Не заменять значениями по
памяти.** Если при реализации что-то разошлось с реальностью — перепроверить источник и обновить
спеку, а не подгонять код под спеку.

### 3.1 VK API

| Факт | Значение | Источник |
|---|---|---|
| Актуальная версия API | **5.199** | dev.vk.com/ru/reference/versions |
| Передача токена | HTTP-заголовок `Authorization: Bearer <token>` | dev.vk.com/ru/api/access-token/getting-started |
| Base URL | `https://api.vk.com/method/<method>` | там же |
| TTL user-токена | 1 час | там же |
| TTL service/community-токена | не ограничен | там же |
| Implicit Flow | **отключён 25.06.2024** | там же |
| Старый Authorization Code Flow | **отключён 25.06.2024** | там же |
| Client Credentials Flow | отключён 17.10.2022 | там же |
| Ранее выданные бессрочные ключи | продолжают работать | там же |

### 3.2 Права доступа (scopes) — критичные ограничения

| Scope | Реальная доступность |
|---|---|
| `messages` (user-токен) | **Новым приложениям не выдаётся.** Только ранее выданные Implicit-ключи |
| `messages` (community-токен) | Выдаётся нормально — это рабочий путь для `messages.*` |
| `video` (user-токен) | «Выдаётся в исключительных случаях» по письму в `devsupport@corp.vk.com` |
| `friends`, `groups`, `wall`, `photos`, `status`, `docs`, `market`, `offline` | Выдаются штатно |

Источник: dev.vk.com/ru/reference/access-rights.

Практический вывод: `messages.*` в реальности работают на **community-токене**, `video.search` — почти
ни у кого. Это фиксируется в README, в реестре методов и в подсказках при ошибках 7/15.

### 3.3 VK ID OAuth (единственный живой способ получить user-токен)

Поддерживаемые grant types: **только** `authorization_code` и `refresh_token`. Device flow нет,
password grant нет.

| Шаг | Endpoint |
|---|---|
| Авторизация (браузер, GET) | `https://id.vk.ru/authorize` |
| Обмен кода и refresh (POST, form-urlencoded) | `https://id.vk.ru/oauth2/auth` |
| Отзыв токена | `https://id.vk.ru/oauth2/revoke` |
| Выход | `https://id.vk.ru/oauth2/logout` |
| Информация о пользователе | `https://id.vk.ru/oauth2/user_info` |

Параметры `authorize`: `response_type=code`, `client_id`, `code_challenge`, `code_challenge_method=S256`,
`redirect_uri`, `state`, `scope`.

Redirect возвращает: `code`, **`device_id`**, `state`.

Обмен кода: `grant_type=authorization_code`, `code_verifier`, `redirect_uri`, `code`, `client_id`,
`device_id`, `state`. **Публичному приложению `client_secret` не нужен** — только PKCE. CLI является
публичным клиентом.

Refresh: `grant_type=refresh_token`, `refresh_token`, `client_id`, `device_id`.

Ответ содержит `access_token`, `refresh_token`, `id_token`, `expires_in`.

`code_verifier`: случайная строка 43–128 символов из `a-z A-Z 0-9 _ -`, новая на каждую авторизацию.
`code_challenge = BASE64URL(SHA256(ASCII(code_verifier)))`.

### 3.4 Legacy direct grant (логин/пароль)

`POST https://oauth.vk.com/token?grant_type=password&client_id=…&client_secret=…&username=…&password=…`

Endpoint на 2026-08-26 **жив** (отвечает, в т.ч. rate-limit-ошибками), но VK допускает к нему в
основном свои официальные клиенты. **Мы не зашиваем чужие `client_id`/`client_secret`** — их
предоставляет пользователь. Обработка `need_validation` (2FA) — интерактивный запрос кода;
`need_captcha` — показать и остановиться, обход не делаем.

### 3.5 Коды ошибок VK

`1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18, 20, 21, 23, 24, 27, 28, 29, 30, 100, 101, 113,
150, 200, 201, 203, 300, 500, 600, 603` — dev.vk.com/ru/reference/errors.

Значимые: `5` авторизация не удалась; `6` слишком много запросов/сек; `7` нет прав; `9` слишком много
однотипных действий (flood control); `10` внутренняя ошибка сервера; `14` требуется captcha; `15`
доступ запрещён; `17` требуется валидация пользователя; `18` страница удалена/заблокирована; `27`
недействителен community-токен; `28` недействителен service-токен; `29` количественный лимит; `30`
приватный профиль.

### 3.6 MCP Python SDK — v2 (API радикально отличается от v1)

Текущая stable-линия — **2.x** (на день research: `2.1.1`). Все туториалы под v1 использовать нельзя.

```python
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from mcp.server.mcpserver.exceptions import ToolError

mcp = MCPServer("VK AI")

@mcp.tool(title="...", annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
async def vk_users_get(user_ids: list[str]) -> UsersResult:
    """Docstring becomes the tool description the model reads."""
```

- Тип-хинты параметров **являются** input schema; `Annotated[..., Field(description=…, ge=…, le=…)]`
  добавляет описания и ограничения; `Literal[...]` даёт enum. Валидация происходит до вызова функции.
- **Аннотация возвращаемого типа является output schema.** Возврат Pydantic-модели даёт
  `structured_content` автоматически.
- `ToolError` — ошибка, которую читает модель (`result.is_error == True`, запрос при этом успешен).
- Транспорты: `mcp.run()` — stdio (по умолчанию);
  `mcp.run(transport="streamable-http", host=…, port=…, streamable_http_path="/mcp", json_response=…,
  stateless_http=…)`. Опции транспорта передаются в `run()`, **не** в конструктор.
- Дефолт HTTP: `host=127.0.0.1`, `port=8000`, путь `/mcp`.
- DNS-rebinding-защита включена по умолчанию и пускает только `Host` вида `127.0.0.1:<port>`,
  `localhost:<port>`, `[::1]:<port>`. Для non-loopback нужен
  `mcp.server.transport_security.TransportSecuritySettings(allowed_hosts=[...], allowed_origins=[...])`.
- `MCPServer(log_level=…)` вызывает `logging.basicConfig()` в момент конструирования и настраивает
  **root**-логгер. Учитывать при настройке своего логирования.
- Клиент из того же пакета: `from mcp import Client`; `async with Client(...) as c: r = await
  c.call_tool(name, args)`; у результата `.content`, `.structured_content`, `.is_error`.
- В stdio stdout **является** транспортом. Ничего не печатать в stdout при работе MCP-сервера.

### 3.7 Схема VK API как источник метаданных

`github.com/VKCOM/vk-api-schema` — официальная JSON Schema VK API, но последний push — апрель 2025,
то есть отставание около года. Решение: **не загружать в runtime**. Используем как офлайн-источник
при генерации curated-реестра методов, каждую запись сверяем по dev.vk.com. В реестре хранится дата
сверки.

### 3.8 Конфигурация MCP-клиентов (проверено)

- **Claude Code:** `claude mcp add --transport stdio vk-ai -- vk-ai mcp`; либо `.mcp.json` (project
  scope) с ключом `mcpServers`. `--` обязателен перед командой сервера.
- **OpenAI Codex:** `~/.codex/config.toml`, таблица `[mcp_servers.<name>]` с полями `command`, `args`,
  `env`, `env_vars`, `cwd`. Есть и команда `codex mcp add`.
- **Cursor:** `~/.cursor/mcp.json` (глобально) или `.cursor/mcp.json` (проект), ключ `mcpServers`.
  Поддерживает подстановки `${env:NAME}`, `${workspaceFolder}`, `${userHome}`.

Форматы клиентов меняются быстро — в README рядом с примером дать ссылку на официальную документацию
клиента.

### 3.9 Версии зависимостей

| Пакет | Версия на 2026-08-26 | Ограничение в проекте |
|---|---|---|
| Python | 3.14 (stable), 3.12/3.13 поддерживаются | `requires-python = ">=3.12"`, `.python-version` = `3.14` |
| mcp | 2.1.1 | `mcp>=2.1,<3` |
| httpx | 0.28.1 | `httpx>=0.28,<0.29` |
| typer | 0.27.1 | `typer>=0.27,<1` |
| rich | 15.0.0 | `rich>=15,<16` |
| pydantic | 2.13.4 | `pydantic>=2.12,<3` |
| platformdirs | 4.11.4 | `platformdirs>=4.11,<5` |
| keyring | 25.7.0 | `keyring>=25.7,<26` |
| pytest | 9.1.1 | dev |
| pytest-asyncio | 1.4.0 | dev |
| respx | 0.23.1 | dev |
| pytest-cov | 7.1.0 | dev |
| ruff | 0.16.4 | dev |
| mypy | 2.3.1 | dev |

**Про `httpx` vs `httpx2`:** `mcp` 2.x зависит от `httpx2` (новый пакет от pydantic). Наш VK-клиент
использует **`httpx` 0.28**, потому что `respx` мокает именно его. Пакеты разные, устанавливаются
рядом, конфликта нет. Не переписывать VK-клиент на `httpx2` без замены стратегии мокинга.

---

## 4. Архитектура

```
                        ┌──────────────────┐        ┌──────────────────┐
                        │   CLI (Typer)    │        │   MCP Server     │
                        │   commands/      │        │   mcp_server/    │
                        └────────┬─────────┘        └────────┬─────────┘
                                 │                            │
                                 └─────────────┬──────────────┘
                                               ▼
                                    ┌────────────────────┐
                                    │   services/        │  чистый async,
                                    │   (business logic) │  без Typer/Rich/MCP
                                    └─────────┬──────────┘
                                              │
                      ┌───────────────────────┼───────────────────────┐
                      ▼                       ▼                       ▼
              ┌──────────────┐        ┌──────────────┐        ┌──────────────┐
              │  registry/   │        │   api/       │        │   auth/      │
              │ метаданные   │        │  VKClient    │◄───────│  токены      │
              │ методов      │        │  errors      │        │  профили     │
              └──────┬───────┘        │  retry       │        │  VK ID OAuth │
                     │                │  pagination  │        └──────────────┘
                     │                └──────┬───────┘
                     │                       ▼
                     │                api.vk.com
                     │
        ┌────────────┴────────────┬────────────────────┐
        ▼                         ▼                    ▼
  MCP read/write        vk_api_method_help      матрица «метод → токен»
  policy                                        (подсказки при ошибках)
```

### 4.1 Правила границ слоёв

Нарушение любого — дефект, а не стилистика.

1. `services/` **не импортирует** `typer`, `rich`, `mcp`. Не печатает ничего. Возвращает данные,
   бросает исключения из `vk_ai.exceptions`.
2. `api/` не знает про профили и конфиг — получает готовые параметры в конструкторе.
3. `commands/` и `mcp_server/tools/` — тонкие: разбор аргументов, вызов сервиса, форматирование.
   Никакой бизнес-логики, никаких прямых обращений к `VKClient`.
4. `registry/` не импортирует ничего из проекта, кроме типов. Это данные.
5. Циклические импорты запрещены. Проверять `ruff` (правило `TID`/`I`) и ревью.

### 4.2 Dependency injection

Без фреймворка и без глобального singleton:

```python
@dataclass(frozen=True, slots=True)
class AppContext:
    settings: Settings
    client_factory: Callable[[], AbstractAsyncContextManager[VKClient]]
```

- CLI строит `AppContext` в root-callback, кладёт в `typer.Context.obj`.
- MCP строит его один раз при старте сервера (в lifespan).
- Тесты подставляют фабрику, возвращающую `VKClient` поверх мок-транспорта.
- `VKClient` — async context manager; один `httpx.AsyncClient` на время команды/сессии сервера,
  connection pooling из коробки.

---

## 5. Структура репозитория

```
vk-ai-cli-mcp/
├── src/vk_ai/
│   ├── __init__.py
│   ├── __main__.py                 # python -m vk_ai
│   ├── version.py                  # __version__ из importlib.metadata
│   ├── constants.py                # VK_API_VERSION, BASE_URL, дефолты
│   ├── exceptions.py
│   ├── config.py                   # Settings, precedence, загрузка TOML
│   ├── context.py                  # AppContext, фабрика клиента
│   ├── output.py                   # рендер table/json/jsonl/raw
│   ├── logging.py                  # настройка + RedactingFilter
│   ├── redaction.py                # redact() — используется logging и errors
│   │
│   ├── auth/
│   │   ├── models.py               # StoredCredentials, TokenKind
│   │   ├── storage.py              # keyring + file fallback
│   │   ├── manager.py              # получение/обновление токена
│   │   ├── oauth.py                # VK ID authorization_code + PKCE + refresh
│   │   └── direct.py               # legacy password grant
│   │
│   ├── api/
│   │   ├── client.py               # VKClient
│   │   ├── errors.py               # маппинг кодов VK → исключения
│   │   ├── params.py               # сериализация параметров, парсер key=value
│   │   ├── retry.py                # политика повторов
│   │   └── pagination.py           # paginate()
│   │
│   ├── registry/
│   │   ├── models.py               # MethodInfo, Access, TokenKind
│   │   ├── methods.py              # curated-реестр (данные)
│   │   └── lookup.py               # поиск, классификация, help
│   │
│   ├── services/
│   │   ├── generic.py              # произвольный вызов метода
│   │   ├── users.py  friends.py  groups.py
│   │   ├── wall.py   messages.py  photos.py  video.py
│   │   └── diagnostics.py          # логика doctor
│   │
│   ├── commands/
│   │   ├── auth.py   api.py   users.py   friends.py  groups.py
│   │   ├── wall.py   messages.py  photos.py  video.py
│   │   ├── doctor.py  mcp.py
│   │   └── _common.py              # общие опции, обработчик ошибок
│   │
│   ├── cli.py                      # сборка Typer-приложения, глобальные опции
│   │
│   └── mcp_server/
│       ├── server.py               # build_server(), запуск транспортов
│       ├── policy.py               # read-only enforcement
│       ├── schemas.py              # Pydantic-модели результатов tools
│       └── tools/
│           ├── api.py      users.py   friends.py  groups.py
│           ├── wall.py     messages.py  photos.py  video.py
│           └── meta.py             # vk_api_method_help
│
├── tests/{unit,integration,fixtures}/
├── docs/{architecture,cli,mcp,security,vk-limitations}.md
├── docs/superpowers/specs/            # эта спека и план
├── .github/workflows/{ci,release}.yml
├── Dockerfile, .dockerignore
├── pyproject.toml, uv.lock, .python-version, .gitignore
├── README.md, CHANGELOG.md, CONTRIBUTING.md, SECURITY.md, LICENSE, CLAUDE.md
```

Пустые файлы «ради структуры» не создавать.

---

## 6. Конфигурация

### 6.1 Порядок приоритетов

```
CLI-опция  >  переменная окружения  >  секция профиля в config.toml  >
глобальная секция config.toml  >  встроенный дефолт
```

Порядок обязателен к документированию в `README.md` и `docs/cli.md` и обязателен к покрытию тестами.

### 6.2 Файл конфигурации

Путь: `platformdirs.user_config_dir("vk-ai-cli-mcp")/config.toml`.
Переопределяется `VK_AI_CONFIG`. **Секретов в файле нет и быть не может.**

```toml
profile = "default"

[defaults]
api_version = "5.199"
timeout = 20.0
retries = 3
output = "table"
lang = "ru"

[defaults.mcp]
read_only = true
max_items = 50
hard_max_items = 200

[profiles.default]
# client_id нужен только для `auth login`; это не секрет
client_id = "51234567"
redirect_port = 8767

[profiles.work]
api_version = "5.199"
output = "json"
```

### 6.3 Переменные окружения

| Переменная | Назначение |
|---|---|
| `VK_TOKEN` | Готовый access-токен. Имеет приоритет над keyring |
| `VK_AI_PROFILE` | Имя профиля |
| `VK_API_VERSION` | Переопределение версии API |
| `VK_AI_CONFIG` | Путь к config.toml |
| `VK_AI_TIMEOUT`, `VK_AI_RETRIES` | Тайминги |
| `VK_AI_OUTPUT` | `table` / `json` / `jsonl` / `raw` |
| `VK_AI_NO_KEYRING` | `1` — не трогать keyring (для CI и headless) |
| `VK_AI_MCP_TOKEN` | Bearer-secret для non-loopback MCP HTTP |

`Settings` — Pydantic-модель, собирается функцией `load_settings(cli_overrides, env, config_path)`.
Модель `frozen=True`. Поле токена в `Settings` **не хранится** — токен добывается через `auth` слой в
момент создания клиента.

---

## 7. Auth

### 7.1 Модель хранения

```python
class TokenKind(StrEnum):
    USER = "user"
    COMMUNITY = "community"
    SERVICE = "service"
    UNKNOWN = "unknown"

class StoredCredentials(BaseModel):
    access_token: SecretStr
    refresh_token: SecretStr | None = None
    device_id: str | None = None       # обязателен для refresh в VK ID
    expires_at: datetime | None = None # None = бессрочный
    kind: TokenKind = TokenKind.UNKNOWN
    scope: str | None = None
    owner_id: int | None = None
```

Все поля с секретами — `SecretStr`, чтобы `repr()` и traceback не раскрывали значение. Это
обязательное требование, а не удобство.

### 7.2 Хранилище

`storage.py` определяет протокол `CredentialStore` с реализациями:

1. `KeyringStore` — основной. Service name `vk-ai-cli-mcp`, username — **имя профиля**. Значение —
   JSON-сериализованные `StoredCredentials`.
2. `FileStore` — fallback, если keyring недоступен (headless Linux без D-Bus, контейнер). Файл
   `platformdirs.user_data_dir("vk-ai-cli-mcp")/credentials/<profile>.json`, режим **0600**,
   каталог 0700. При использовании — предупреждение в stderr **один раз за запуск**.
3. `EnvStore` — read-only, поверх `VK_TOKEN`. Приоритет выше остальных, запись невозможна.

Порядок разрешения токена: `VK_TOKEN` → keyring → файл. `VK_AI_NO_KEYRING=1` исключает keyring.

### 7.3 VK ID OAuth (`vk-ai auth login`)

1. Генерируем `code_verifier` (64 символа из разрешённого алфавита) и `state` (32 символа).
2. Считаем `code_challenge = base64url(sha256(code_verifier))` без паддинга.
3. Поднимаем локальный HTTP-сервер на `127.0.0.1:<redirect_port>` (по умолчанию 8767). **Порт
   фиксированный, а не «первый свободный»:** VK ID сверяет `redirect_uri` со списком, заданным в
   настройках приложения, поэтому адрес должен совпадать байт в байт. Порт занят → внятная ошибка
   с предложением `--redirect-port` (и напоминанием добавить новый URI в настройки приложения),
   а не молчаливое переключение.
4. Открываем браузер (`webbrowser.open`). В stderr печатаем URL — на случай headless.
5. Ждём GET на `/callback` с `code`, `device_id`, `state`. Таймаут 300 с. Проверяем `state`
   константно-временным сравнением; несовпадение → `AuthenticationError`, обмен не выполняется.
6. Отдаём в браузер аккуратную HTML-страницу «можно закрыть окно», гасим сервер.
7. `POST https://id.vk.ru/oauth2/auth` с `grant_type=authorization_code`, `code_verifier`,
   `redirect_uri`, `code`, `client_id`, `device_id`, `state`. **Без `client_secret`.**
8. Сохраняем `access_token`, `refresh_token`, `device_id`, `expires_at = now + expires_in`,
   `kind=USER`.

Опции: `--scope` (по умолчанию `friends,groups,wall,photos,offline`), `--client-id` (перекрывает
конфиг), `--profile`, `--no-browser` (только напечатать URL), `--timeout`.

### 7.4 Авто-refresh

`AuthManager.get_access_token()`:

- Нет `expires_at` → отдать как есть (бессрочный ключ).
- `expires_at - now > 60 с` → отдать как есть.
- Иначе, если есть `refresh_token` и `device_id` → `POST /oauth2/auth` с `grant_type=refresh_token`,
  сохранить новую пару, отдать новый токен.
- Иначе → `AuthenticationError` с подсказкой выполнить `vk-ai auth login`.

Дополнительно: если VK вернул ошибку `5` при живом `refresh_token` — **однократно** обновить токен и
повторить исходный запрос. Ровно один раз, без рекурсии.

Обновление токена внутри одной команды защищено `asyncio.Lock`, чтобы параллельные запросы не
инициировали несколько refresh.

### 7.5 Legacy direct grant (`vk-ai auth login --password`)

`POST https://oauth.vk.com/token`, `grant_type=password`, поля `client_id`, `client_secret`,
`username`, `password`, `2fa_supported=1`, `scope`.

- `client_id` и `client_secret` **предоставляет пользователь** (опции/конфиг/env). Значения официальных
  клиентов VK в коде и документации не приводятся.
- Пароль читается hidden-prompt'ом либо из `VK_PASSWORD`; в argv не передаётся никогда.
- Ответ `error=need_validation` → запросить код 2FA, повторить с `code=<…>`.
- Ответ `error=need_captcha` → показать `captcha_sid`/`captcha_img` и остановиться с exit code 3.
  Автоматический обход не реализуется ни в каком виде.
- README обязан честно сообщать: VK допускает к этому endpoint преимущественно свои официальные
  клиенты, и со сторонним приложением метод может не работать.

### 7.6 Команды auth

| Команда | Поведение |
|---|---|
| `auth login` | VK ID OAuth (см. 7.3) |
| `auth login --password` | Legacy direct grant (см. 7.5) |
| `auth set-token` | Hidden prompt. Значение из argv **не принимается** |
| `auth status` | Профиль, наличие токена, тип, срок, scope. Сам токен не печатается никогда |
| `auth whoami` | `users.get` без параметров → текущий пользователь/сообщество |
| `auth remove-token` | Удаление из хранилища; `--revoke` дополнительно дёргает `/oauth2/revoke` |
| `auth profiles` | Список профилей с признаком наличия токена |

---

## 8. VK API client

### 8.1 Интерфейс

```python
class VKClient:
    def __init__(
        self,
        token_provider: Callable[[], Awaitable[str]],
        *,
        api_version: str = VK_API_VERSION,
        timeout: float = 20.0,
        retries: int = 3,
        lang: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,  # точка подмены в тестах
    ) -> None: ...

    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, *exc: object) -> None: ...

    async def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any: ...
    async def call_raw(self, method: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]: ...
```

- `call()` возвращает содержимое поля `response`.
- `call_raw()` возвращает весь JSON-конверт VK.
- `token_provider` — корутина; именно она даёт авто-refresh, не трогая клиент.

### 8.2 Требования к запросу

- URL строится **только** как `https://api.vk.com/method/{method}`. Имя метода валидируется
  регуляркой `^[a-zA-Z][a-zA-Z0-9]*\.[a-zA-Z][a-zA-Z0-9]*$` до сборки URL. Ни `method`, ни `params`
  не могут изменить хост, схему или путь. Это защита от SSRF — обязательна и покрыта тестом.
- Заголовки: `Authorization: Bearer <token>`, `User-Agent: vk-ai-cli-mcp/<version>`,
  `Accept: application/json`.
- Метод HTTP — `POST` с телом `application/x-www-form-urlencoded` (длинные списки id не упираются в
  лимит длины URL).
- Обязательный параметр `v=<api_version>`; `lang`, если задан.
- Один `httpx.AsyncClient` на жизнь объекта; `httpx.Limits(max_connections=10,
  max_keepalive_connections=5)`; `httpx.Timeout(timeout, connect=min(timeout, 10))`.
- `follow_redirects=False`.

### 8.3 Сериализация параметров

`params.py::encode_params(params) -> dict[str, str]`:

- `bool` → `"1"` / `"0"`
- `None` → параметр **выбрасывается**
- `list`/`tuple`/`set` → элементы через запятую (формат VK)
- `dict` → компактный JSON (`separators=(",", ":")`, `ensure_ascii=False`)
- `int`/`float` → `str()`
- `str` → как есть
- прочее → `TypeError`

### 8.4 Обработка ответа

1. HTTP < 200 или >= 300 → `NetworkError` (5xx и 429 — retryable) с кодом статуса.
2. Тело не парсится как JSON → `VKAPIError` подкласса `MalformedResponseError`. В сообщение попадает
   **не более 200 символов** тела, пропущенных через `redact()`.
3. Есть ключ `error` → построить исключение по `error_code` (см. 8.5).
4. Есть ключ `response` → вернуть.
5. Ни `error`, ни `response` → `MalformedResponseError`.

### 8.5 Иерархия исключений

```
VKAIError
├── ConfigurationError            exit 3
├── AuthenticationError           exit 3
├── NetworkError                  exit 5
│   └── TimeoutError
├── VKAPIError                    exit 4
│   ├── VKPermissionError         коды 7, 15, 30, 200, 201, 203
│   ├── VKAuthError               коды 5, 27, 28
│   ├── VKRateLimitError          коды 6, 9, 29
│   ├── VKCaptchaError            код 14   (несёт captcha_sid, captcha_img)
│   ├── VKValidationError         код 17   (несёт redirect_uri)
│   ├── VKNotFoundError           коды 18, 100, 113
│   └── MalformedResponseError
└── MCPPolicyError                exit 6
```

`VKAPIError` содержит: `code`, `message` (текст VK), `method`, `params` (**прогнанные через
`redact()`**), `request_params` из ответа VK (тоже redacted), и безопасные дополнительные поля.

`__repr__` и `__str__` не должны содержать токен ни при каких входных данных. Это обязательный тест.

К `VKPermissionError` прикрепляется подсказка из реестра: какой тип токена и какой scope нужен для
этого метода.

### 8.6 Политика повторов

Retryable:

- сетевые ошибки транспорта (`httpx.TransportError`);
- HTTP 429 и 5xx;
- VK-коды `1`, `6`, `10`.

Не retryable **никогда**: `5`, `7`, `9`, `14`, `15`, `17`, `18`, `29`, `30`, любые 4xx кроме 429,
`MalformedResponseError`.

**Разрешение на повтор по типу операции:**

- Метод классифицирован в реестре как `READ` → повторы разрешены.
- Метод классифицирован как `WRITE` → повторы **запрещены**, кроме единственного исключения:
  `messages.send`, где VK предоставляет штатный `random_id`. `random_id` генерируется один раз до
  первой попытки и переиспользуется при повторе — тогда VK дедуплицирует сам.
- Метод неизвестен реестру → считается `WRITE`, повторы запрещены.

Backoff: `delay = min(base * 2**attempt, max_delay) * (0.5 + random()/2)`, `base=0.5`, `max_delay=8`.
При `VKRateLimitError` с известным интервалом — уважать его. Число попыток — `retries` из настроек.

### 8.7 Пагинация

```python
async def paginate(
    client: VKClient, method: str, params: dict[str, Any], *,
    limit: int | None = None, offset: int = 0,
    page_size: int = 100, max_items: int = 1000,
) -> AsyncIterator[Any]: ...
```

- Работает по схеме VK `offset`/`count`, читает `count` и `items` из ответа.
- `--all` использует `max_items` как предохранитель (по умолчанию **1000**), перекрывается
  `--max-items`. При достижении лимита в stderr идёт предупреждение, а в JSON-выводе ставится
  `"truncated": true`. Молчаливого усечения быть не должно.
- Останов: пустой `items`, достигнут `count`, достигнут `limit`/`max_items`.
- Асинхронный генератор — большие выборки не держатся в памяти целиком; `jsonl` печатает по мере
  поступления.

---

## 9. Реестр методов

Один источник правды сразу для трёх задач: MCP-политика, `vk_api_method_help`, подсказки об ошибках
прав.

```python
class Access(StrEnum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"

class MethodInfo(BaseModel):
    name: str                       # "wall.get"
    access: Access
    token_kinds: frozenset[TokenKind]
    scope: str | None
    summary: str                    # одна строка, английский
    params: tuple[ParamInfo, ...]   # только ключевые параметры, не полный список
    note: str | None = None         # ограничение доступности
    verified_on: date               # дата сверки с dev.vk.com
```

- Объём: 80–120 методов, покрывающих users, friends, groups, wall, messages, photos, video, utils,
  account, board, likes, market, docs, status.
- Генерируется один раз из офлайн-копии `VKCOM/vk-api-schema`, каждая запись сверяется по
  dev.vk.com. Ручные правки допустимы и ожидаемы.
- `DESTRUCTIVE` — удаление и необратимые действия (`*.delete`, `*.remove*`, `*.ban`, `*.unban`,
  `messages.deleteConversation` и т. п.).
- Классификация неизвестного метода: `lookup.classify(name)` возвращает `None`, и все потребители
  трактуют `None` как write/небезопасно.

Эвристики по префиксу имени (`get*` = read) допустимы **только** как подсказка в `vk-ai api call`
для человека и **никогда** как основание пустить метод в read-only MCP.

---

## 10. Services

Каждый сервис — модуль с async-функциями, первым аргументом `client: VKClient`.

```python
async def get_users(client: VKClient, user_ids: Sequence[str], fields: Sequence[str] | None = None,
                    name_case: str | None = None) -> list[VKUser]: ...
```

Модели ответов — Pydantic с `model_config = ConfigDict(extra="allow")`, чтобы новые поля VK не ломали
парсинг. Типизируем только то, что реально показываем: `VKUser`, `VKGroup`, `VKWallPost`, `VKMessage`,
`VKPhotoAlbum`, `VKPhoto`, `VKVideo`, `VKConversation`. Всё остальное — `dict[str, Any]`.

Набор операций (все проверены как существующие; в скобках — реальное ограничение):

| Область | Сервисы |
|---|---|
| users | `users.get`, `users.search` (user-токен) |
| friends | `friends.get`, `friends.getMutual` |
| groups | `groups.get`, `groups.getById`, `groups.search` (user-токен), `groups.getMembers` |
| wall | `wall.get`, `wall.getById`, `wall.search`, `wall.post` (write), `wall.delete` (destructive) |
| messages | `messages.getConversations`, `messages.getHistory`, `messages.send` (write) — **community-токен** |
| photos | `photos.getAlbums`, `photos.get`, `photos.getById` |
| video | `video.get`, `video.search` — **scope `video` по спецразрешению** |
| utils | `utils.resolveScreenName`, `utils.getServerTime` |
| generic | произвольный метод через `VKClient.call` |

`services/diagnostics.py` содержит логику `doctor` и возвращает структуру, а не печатает.

---

## 11. Вывод и коды выхода

### 11.1 Режимы

| Режим | Назначение | Формат |
|---|---|---|
| `table` | Человек, TTY. По умолчанию | Rich-таблица |
| `json` | Скрипты и агенты | `{"ok": true, "data": …}` одним объектом |
| `jsonl` | Большие коллекции, стриминг | по одному объекту коллекции на строку, **без** wrapper |
| `raw` | Максимально близко к VK | голое содержимое `response` VK |

Шорткаты `--json`, `--jsonl`, `--raw` эквивалентны `--output <mode>`.

- В `json`/`jsonl`/`raw` в stdout не попадает ничего, кроме данных: ни ANSI, ни прогресс-баров, ни
  предупреждений. Всё это — в stderr.
- Если stdout не TTY, `table` автоматически деградирует до простого текста без ANSI. Явно заданный
  `--output table` уважается, но цвета отключаются.
- Ошибка в машинных режимах печатается в **stdout** как `{"ok": false, "error": {...}}` и дублируется
  человекочитаемой строкой в stderr. Это позволяет `... --json | jq .ok` работать и на ошибке.

```json
{"ok": false,
 "error": {"type": "vk_permission_error", "code": 7, "message": "…",
           "method": "wall.post", "hint": "requires user token with scope 'wall'"}}
```

`type` — стабильный snake_case-идентификатор класса исключения. Список типов документируется и
считается публичным контрактом.

### 11.2 Коды выхода

| Код | Значение |
|---|---|
| 0 | успех |
| 2 | ошибка использования CLI (неверные аргументы) |
| 3 | ошибка конфигурации или аутентификации |
| 4 | ошибка VK API |
| 5 | сетевая ошибка / таймаут |
| 6 | запрещено политикой read-only |

Маппинг реализован в одном месте — `commands/_common.py::handle_errors`, декорирующем каждую команду.

---

## 12. Логирование и redaction

### 12.1 redaction

`redaction.py::redact(value: Any) -> Any` — рекурсивно обходит dict/list/tuple/str:

- Ключи (без учёта регистра, по подстроке): `access_token`, `token`, `refresh_token`, `client_secret`,
  `secret`, `password`, `authorization`, `code_verifier`, `code_challenge`, `captcha_key`, `api_key`,
  `sig` → значение заменяется на `"***"`.
- **Не редактируются** голые `code` и `key`: `code` — это `error_code` VK, а `key` встречается в
  безобидных полях. Затирание их сломало бы вывод ошибок. Секретные варианты перечислены выше
  полными именами намеренно.
- Строковые значения дополнительно проверяются регуляркой на форму VK-токена
  (`vk1\.a\.[A-Za-z0-9_-]+` и hex-строка длиной ≥ 40) → замена на `"***"`.
- Глубина ограничена (например 12) — защита от рекурсии.

Применяется в: logging-фильтре, конструкторе `VKAPIError`, машинном выводе ошибок, `doctor`.

### 12.2 logging

- Все логи — в **stderr**, всегда. `logging.StreamHandler(sys.stderr)`.
- `--verbose` (`-v`) → DEBUG, `--quiet` (`-q`) → ERROR, дефолт → WARNING.
- На корневой логгер проекта вешается `RedactingFilter`, применяющий `redact()` к `record.args` и к
  отформатированному сообщению.
- В MCP stdio-режиме stdout — транспорт. Логи туда не пишутся ни при каких обстоятельствах.
  Учитывать, что `MCPServer(log_level=…)` перенастраивает root-логгер: наш handler ставится **после**
  конструирования сервера.

---

## 13. CLI

### 13.1 Дерево команд

```
vk-ai
├── auth      login | set-token | status | whoami | remove-token | profiles
├── api       call
├── users     get | search
├── friends   list | mutual
├── groups    list | get | search | members
├── wall      get | search | post | delete
├── messages  conversations | history | send
├── photos    albums | list
├── video     list | search
├── doctor
└── mcp       (serve по умолчанию)
```

### 13.2 Глобальные опции (root callback)

`--profile`, `--output/-o`, `--json`, `--jsonl`, `--raw`, `--api-version`, `--timeout`, `--retries`,
`--verbose/-v`, `--quiet/-q`, `--version`, `--install-completion`, `--show-completion`.

Shell completion — штатный механизм Typer, без своей архитектуры.

### 13.3 `vk-ai api call` — generic-доступ

```bash
vk-ai api call users.get --param user_ids=1
vk-ai api call wall.get --param owner_id=-1 --param count=20 --json
vk-ai api call users.get --params-json '{"user_ids":[1,2],"fields":["photo_200","city"]}'
echo '{"user_ids":[1]}' | vk-ai api call users.get --params-stdin
vk-ai api call users.get --param user_ids=1 --raw
```

Парсер `key=value` (`params.py::parse_kv`), **без `eval` и без `ast.literal_eval` по произвольной
строке**:

1. `true`/`false` (регистронезависимо) → bool
2. `null`/`none` → None
3. целое по regex `^-?\d+$` → int
4. число с плавающей точкой по regex → float
5. значение начинается с `[` или `{` → пробуем `json.loads`; при неудаче — строка
6. иначе строка

Повтор одного ключа → список. Источники параметров взаимоисключающи: `--param` / `--params-json` /
`--params-stdin`; комбинация даёт exit 2.

Дополнительно: `--dry-run` печатает, какой метод и какие параметры (redacted) будут отправлены, и
выходит с кодом 0, ничего не вызывая.

CLI **не применяет** MCP read-only политику (это инструмент человека), но перед `DESTRUCTIVE`-методом
в TTY спрашивает подтверждение. `--yes` снимает вопрос. В non-TTY без `--yes` — exit 2 с внятным
сообщением. Для `READ` и обычных `WRITE` подтверждение не спрашивается.

### 13.4 Пагинация в командах

`--limit`, `--offset`, `--all`, `--max-items`. `--all` без `--max-items` использует значение из
настроек (1000).

### 13.5 `vk-ai doctor`

Проверки: версия пакета и Python; путь и валидность config.toml; активный профиль; доступность
keyring; наличие токена (**без вывода значения**); срок жизни токена; права на файлы хранилища;
сетевая доступность `api.vk.com`; валидность токена (`users.get`); определение владельца токена и его
типа; версия API; наличие и версия MCP SDK; доступность порта для MCP HTTP.

Вывод: человекочитаемый чеклист (`ok` / `warn` / `fail` + подсказка) либо
`{"ok": …, "data": {"checks": [{"name","status","detail","hint"}]}}` при `--json`.
Exit 0, если нет `fail`; иначе 3.

---

## 14. MCP-сервер

### 14.1 Запуск

```bash
vk-ai mcp                                     # = serve --transport stdio
vk-ai mcp serve --transport stdio
vk-ai mcp serve --transport streamable-http --host 127.0.0.1 --port 8765
vk-ai mcp --allow-write
```

Опции: `--transport {stdio,streamable-http}`, `--host`, `--port`, `--path` (по умолчанию `/mcp`),
`--allow-write`, `--allow-remote`, `--profile`, `--max-items`.

### 14.2 Политика read/write

`mcp_server/policy.py`:

```python
class Policy(BaseModel):
    allow_write: bool = False

    def check(self, method: str) -> None:
        """Бросает MCPPolicyError, если метод запрещён в текущем режиме."""
```

Правила:

1. По умолчанию `allow_write=False`.
2. `READ` → разрешено всегда.
3. `WRITE` и `DESTRUCTIVE` → только при `allow_write=True`.
4. **Метод, отсутствующий в реестре, в read-only режиме запрещён.** Никаких эвристик по имени.
5. Отказ → `MCPPolicyError`, который tool превращает в `ToolError` с текстом вида:
   `"Method 'wall.post' is a write operation. This server runs read-only; restart with --allow-write to enable it."`

Политика применяется в **одном** месте — в обёртке вызова сервиса, а не в каждом tool отдельно.
Typed write-tools регистрируются только при `allow_write=True`, чтобы агент не видел недоступных
инструментов в `tools/list`.

### 14.3 Набор инструментов

| Tool | Аннотации | Регистрируется |
|---|---|---|
| `vk_get_current_user` | read_only, open_world | всегда |
| `vk_users_get` | read_only, open_world | всегда |
| `vk_users_search` | read_only, open_world | всегда |
| `vk_friends_get` | read_only, open_world | всегда |
| `vk_groups_get` | read_only, open_world | всегда |
| `vk_groups_search` | read_only, open_world | всегда |
| `vk_wall_get` | read_only, open_world | всегда |
| `vk_messages_get_history` | read_only, open_world | всегда |
| `vk_photos_get` | read_only, open_world | всегда |
| `vk_video_search` | read_only, open_world | всегда |
| `vk_api_method_help` | read_only, **open_world=False** (локальный реестр) | всегда |
| `vk_api_call` | зависит от режима (см. ниже) | всегда |
| `vk_wall_post` | destructive=False, idempotent=False, open_world | только `--allow-write` |
| `vk_messages_send` | destructive=False, **idempotent=True** (random_id), open_world | только `--allow-write` |

`vk_api_call` в read-only помечается `read_only_hint=True`; при `--allow-write` — `read_only_hint=False`,
`destructive_hint=True`. Аннотации — это подсказки клиенту, а не защита; настоящая защита — `policy.check()`.

Схема `vk_api_call`:

```json
{"method": "users.get", "params": {"user_ids": [1], "fields": ["photo_200", "city"]}}
```

### 14.4 Structured output и размеры

- Возвращаемый тип каждого tool — Pydantic-модель; SDK строит из неё output schema сам.
- Общая форма коллекций: `{"items": [...], "count": <int|null>, "truncated": <bool>}`.
- `max_items` по умолчанию **50**, жёсткий потолок **200**. Запрос сверх потолка обрезается,
  `truncated=true` выставляется всегда честно.
- Поля объектов прореживаются до полезных для агента (id, имя, ссылка, дата, текст); полный объект
  доступен через `vk_api_call`.
- Никакого декоративного текста в результатах.

### 14.5 Безопасность транспорта

- `streamable-http` слушает `127.0.0.1` по умолчанию. DNS-rebinding-защита SDK остаётся включённой.
- Bind на non-loopback требует `--allow-remote`. Без него — отказ с exit 2 и объяснением.
- При `--allow-remote` обязателен bearer-secret из `VK_AI_MCP_TOKEN`; его отсутствие — отказ с exit 2.
  Проверка — ASGI-middleware поверх приложения сервера, сравнение `hmac.compare_digest`.
  При старте в stderr печатается предупреждение о рисках.
- `TransportSecuritySettings(allowed_hosts=…, allowed_origins=…)` заполняется из фактического
  `--host`/`--port`.
- README рекомендует reverse proxy с TLS как предпочтительный способ выставить сервер наружу.

---

## 15. Ограничения VK — как их подавать

Отдельный `docs/vk-limitations.md` + сжатая таблица в README + подсказки в рантайме.

| Область | Ограничение |
|---|---|
| `messages.*` | User-токен со scope `messages` новым приложениям не выдаётся. Рабочий путь — **community-токен**. Typed-команды реализованы полностью и работают на нём |
| `video.search` | Требует scope `video`, выдаваемый по индивидуальному согласованию через `devsupport@corp.vk.com` |
| `users.search`, `groups.search` | Только user-токен; service-токен не подходит |
| User-токен | Живёт 1 час. Без `offline` в scope и без refresh придётся логиниться заново |
| Direct grant (логин/пароль) | VK допускает преимущественно свои официальные клиенты; со сторонним приложением может не работать |
| Captcha (код 14) | Показываем `captcha_sid`/`captcha_img` и останавливаемся. Обход не реализуется |
| Валидация (код 17) | Показываем `redirect_uri`, дальше действует пользователь |
| `messages.send` | Требует `random_id`; мы генерируем его автоматически |

Ни одно ограничение не маскируется и не обходится. Команда реализуется полностью либо не
реализуется вовсе с объяснением в README.

---

## 16. Тесты

`pytest` + `pytest-asyncio` (`asyncio_mode = "auto"`) + `respx` + `pytest-cov`. Реальный VK API в
тестах не вызывается никогда.

### 16.1 Обязательное покрытие

**API-ядро:** успешный ответ; ошибка VK; HTTP 5xx; HTTP 429; таймаут; невалидный JSON; ответ без
`response` и без `error`; повторы и backoff; **отсутствие повтора для write-метода**; повтор
`messages.send` с тем же `random_id`; сериализация всех типов параметров; отклонение имени метода,
пытающегося вылезти за пределы `api.vk.com` (`../`, полный URL, пустое имя).

**Auth:** приоритет `VK_TOKEN` над keyring; fallback на файл и права 0600; PKCE — корректность
`code_challenge`; отклонение несовпадающего `state`; обмен кода; refresh по истечении; однократный
повтор после ошибки 5; direct grant с `need_validation`; direct grant с `need_captcha` (останов);
профили изолируют ключи в keyring.

**Redaction:** токен не появляется в `str(exc)`, `repr(exc)`, traceback, логах DEBUG, JSON-выводе
ошибки, выводе `doctor`, `--dry-run`. Отдельный тест: прогон всех веток на подставном токене-маркере
с `assert MARKER not in captured`.

**Config:** полная цепочка приоритетов; переопределение профилем; env; отсутствующий файл конфигурации.

**Output:** валидность JSON; отсутствие ANSI в json/jsonl/raw; jsonl построчно; `truncated` при
достижении лимита; ошибка в машинном режиме имеет форму `{"ok": false, ...}`.

**CLI:** через `typer.testing.CliRunner` — `--help` каждой группы; `--version`; все коды выхода;
`api call` со всеми тремя источниками параметров; их взаимоисключение; подтверждение destructive в
TTY и отказ в non-TTY; `doctor --json`; команда без токена падает с кодом 3 и не печатает токен.

**MCP:** регистрация ожидаемого набора tools; корректность аннотаций; typed-tool возвращает
`structured_content`; `vk_api_call` на read-методе; отказ на write-методе в read-only (внутри MCP это `ToolError`
с `result.is_error == True`, а **не** exit code — код 6 относится только к CLI); отказ на
неизвестном методе в read-only; успех write при `--allow-write`; отсутствие
write-tools в `tools/list` в read-only; усечение больших коллекций и флаг `truncated`; отказ bind на
non-loopback без `--allow-remote`.

**MCP e2e:** отдельный тест поднимает сервер и подключается настоящим `mcp.Client` из SDK, вызывает
`tools/list` и один tool. Проверка только Python-функций напрямую **недостаточна** — это явное
требование.

### 16.2 Integration-тесты

`@pytest.mark.integration`, по умолчанию исключены (`addopts = "-m 'not integration'"`). Пропускаются,
если нет `VK_TOKEN`. CI их не запускает и настоящий токен не требует.

### 16.3 Покрытие

Цель — **≥ 85 %** для `api/`, `auth/`, `config`, `output`, `redaction`, `registry`, `mcp_server/policy`.
Погоня за 100 % не ведётся. `fail_under` в конфиге ставится на 80, чтобы CI не был хрупким.

---

## 17. Packaging, CI, release

### 17.1 pyproject.toml

- Build backend: `hatchling`. Layout `src/`.
- `requires-python = ">=3.12"`.
- Entry points:
  ```toml
  [project.scripts]
  vk-ai = "vk_ai.cli:main"
  vk-ai-cli-mcp = "vk_ai.cli:main"
  ```
  `main()` — обёртка над Typer-приложением (не сам объект `app`).
- Опциональная группа `[project.optional-dependencies] mcp` не нужна: MCP входит в основные
  зависимости, потому что `vk-ai mcp` — заявленная функция продукта.
- Metadata: description, readme, license (MIT), authors, classifiers (включая
  `Programming Language :: Python :: 3.12/3.13/3.14`, `Environment :: Console`,
  `Topic :: Internet`), project URLs (Homepage, Repository, Issues, Changelog).
- Keywords: `vk`, `vkontakte`, `vk-api`, `vkontakte-api`, `vk-cli`, `vkontakte-cli`, `ai`, `ai-cli`,
  `mcp`, `mcp-server`, `model-context-protocol`, `claude`, `claude-code`, `codex`, `cursor`,
  `ai-agent`, `ai-agents`, `automation`.
- `ruff`: line-length 100, target py312, набор правил `E,F,I,N,UP,B,SIM,RUF,ANN,S,TID`;
  в тестах послабления для `S101` и `ANN`.
- `mypy`: `strict = true` для `src/vk_ai`. `# type: ignore` — только с кодом ошибки и комментарием
  почему. Массового игнорирования быть не должно.
- Версия — в одном месте: `[project] version = "0.1.0"`; `vk_ai/version.py` читает
  `importlib.metadata.version("vk-ai-cli-mcp")` с fallback на `"0.0.0+unknown"`.

### 17.2 CI (`.github/workflows/ci.yml`)

Триггеры: `push` в `main`, `pull_request`. Матрица Python `3.12`, `3.13`, `3.14` на `ubuntu-latest`.

Шаги: checkout → `astral-sh/setup-uv` с включённым кэшем → `uv sync --all-extras --dev` →
`uv run ruff check .` → `uv run ruff format --check .` → `uv run mypy src` →
`uv run pytest --cov=vk_ai --cov-report=term-missing` → `uv build`.

`VK_AI_NO_KEYRING=1` в env job'а — в CI нет D-Bus.

### 17.3 Release (`.github/workflows/release.yml`)

Триггер: тег `v*`. Job `build` прогоняет тесты и `uv build`. Job `publish` — `pypa/gh-action-pypi-publish`
с `permissions: id-token: write` (**PyPI Trusted Publishing / OIDC**), запускается только после
успешного `build`. Токенов PyPI в репозитории нет.

В `docs/` и в финальном отчёте — что владельцу нужно включить на стороне PyPI и GitHub.

### 17.4 Docker

Нужен только для развёртывания MCP через Streamable HTTP; основной способ запуска CLI — не Docker.

- База `python:3.14-slim`, multi-stage.
- Установка по lock-файлу (`uv sync --frozen --no-dev`) — воспроизводимо.
- Пользователь non-root (uid/gid 1000), `USER` до `ENTRYPOINT`.
- Токенов в образе нет; передаются через env или смонтированный keyring-less профиль.
- `.dockerignore` исключает `.git`, `tests`, `docs`, `.venv`, `__pycache__`.
- `ENTRYPOINT ["vk-ai"]`, `CMD ["mcp","serve","--transport","streamable-http","--host","0.0.0.0"]` —
  и в документации явно сказано, что `0.0.0.0` внутри контейнера безопасен только за обратным прокси
  и требует `--allow-remote` + `VK_AI_MCP_TOKEN`.

---

## 18. Документация

`README.md` — **английский**, SEO-ориентированный. H1: `# VK AI CLI — VKontakte API CLI & MCP Server`.

Структура: intro → badges → Features → Why VK AI CLI → Installation → Quick start → Authentication →
CLI usage → Generic VK API calls → JSON / automation → MCP server → Claude Code → OpenAI Codex →
Cursor → MCP tools → Read-only mode and write access → Profiles → Configuration → Environment
variables → VK API limitations → Docker / Streamable HTTP → Security → Development → Testing →
Contributing → License.

Ключевые фразы (`VK CLI`, `VK MCP Server`, `VKontakte API CLI`, `Claude Code VK`, `Codex VK`,
`Cursor VK`, `VK AI agent`) вплетаются естественно в H1, intro, заголовки и описания. Отдельного
блока-простыни из keywords быть не должно.

Требование: **каждая команда в README существует в коде**. Расхождение README и CLI — дефект.

Прочие документы: `docs/architecture.md`, `docs/cli.md`, `docs/mcp.md`, `docs/security.md`,
`docs/vk-limitations.md`, `CHANGELOG.md` (формат Keep a Changelog), `CONTRIBUTING.md` (только реально
работающие команды), `SECURITY.md` (хранение токенов, риски env-переменных, read-only по умолчанию,
риски удалённого MCP, redaction, порядок сообщения об уязвимости — и прямой запрет публиковать токены
в issues), `CLAUDE.md` (архитектурные инварианты для будущих сессий).

---

## 19. Definition of Done

1. `uv sync --all-extras --dev` проходит.
2. `uv run ruff check .` — чисто.
3. `uv run ruff format --check .` — чисто.
4. `uv run mypy src` — чисто, без массовых `type: ignore`.
5. `uv run pytest` — зелёный, покрытие ядра ≥ 85 %.
6. `uv build` собирает sdist и wheel.
7. `vk-ai --help`, `--version`, `auth --help`, `api --help`, `mcp --help`, `doctor --help` работают.
8. `vk-ai doctor --json` даёт валидный JSON.
9. Команда без токена завершается кодом 3, и токен нигде не печатается.
10. `vk-ai api call` работает во всех трёх формах передачи параметров.
11. `vk-ai mcp` поднимает stdio-сервер, к которому подключается настоящий `mcp.Client`.
12. MCP в read-only отклоняет write-метод и неизвестный метод; `--allow-write` их включает.
13. README соответствует фактическому CLI, все примеры воспроизводимы.
14. В репозитории нет ни одного секрета.
15. CI и release workflow на месте.

## 20. Follow-ups (вне v0.1.0)

- `vk-ai auth import-url` для headless-серверов без браузера.
- Headless-браузерный логин через Playwright.
- `execute`-батчинг VK для снижения числа запросов.
- Расширение реестра методов и автоматическая сверка со схемой VK.
- MCP resources и prompts (сейчас только tools).
