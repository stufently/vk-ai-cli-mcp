# vk-ai-cli-mcp — cookie-first HTTP дизайн-спецификация

- **Дата:** 2026-08-26
- **Статус:** актуальная; auth/profile v0.1, account/audio v0.2, typed social/MCP v0.3 и
  browser-like HTTP transport v0.3.1 реализованы
- **Заменяет:** browser-first спецификацию от той же даты
- **Язык этой спецификации:** русский; код, README, сообщения и docstrings — английский

## 1. Решение

Основной runtime авторизуется как веб-клиент VK по HTTP и сохраняет cookie-сессию (`remixsid` и
связанные cookies). Реальный браузер и приложение в VK Developers не требуются.

За основу берётся поддерживаемая библиотека `vk_api==11.10.1`:

- повторно используем её современный VK ID web-login, OTP и cookie jar;
- отключаем этап `_api_login`, который получает user token для `app_id`;
- не вызываем официальный VK API без отдельного явного backend;
- не сохраняем пароль, OTP или captcha answer;
- cookies храним локально с правами `0600` и считаем bearer credential.

Playwright остаётся необязательным follow-up для неизвестных challenges. В v0.1 он не является
зависимостью и не нужен для обычного входа.

## 2. Что именно эмулируется

Последовательность соответствует web-login, уже реализованному в `vk_api`:

1. GET главной страницы VK и получение анонимных login cookies.
2. `auth.validateAccount` с параметрами, полученными для VK web login.
3. OTP через поддержанный VK способ, если он запрошен.
4. `connect_authorize` с логином и паролем.
5. Получение `remixsid`.
6. Проверка сессии через обычную web-страницу `/feed.php`.

После шага 5 стандартный `vk_api` вызывает `_api_login` для получения токена Desktop app. Наш
`CookieOnlyVkApi` переопределяет этот метод и ничего не делает. Это является обязательным regression
test: ни `oauth.vk.ru/authorize`, ни `auth.getOauthToken` не должны вызываться.

## 3. Границы и риски

- Это неофициальная автоматизация web endpoints; VK может изменить login flow или заблокировать
  автоматизированный вход.
- Login rate limit строгий: одна активная попытка на профиль, без автоматических повторов.
- Flood Control немедленно останавливает вход и сообщает retry-later без смены IP или обхода.
- Captcha не решается сервисом; CLI может показать URL и принять ручной ответ владельца.
- Нет proxy rotation, случайной смены fingerprint, official-app credential injection или token
  scraping. Одна стабильная Chrome-совместимая TLS/HTTP2-сигнатура используется всей сессией.
- Нет массовой регистрации, рассылок, инвайтинга, накрутки и автоматизации чужих аккаунтов.
- Private web endpoints нестабильны; каждый поддерживаемый action имеет отдельный адаптер и fixture.
- Generic raw HTTP request не экспортируется через MCP.

## 4. Архитектура

```text
 CLI commands                  MCP tools
      |                            |
      +-------------+--------------+
                    v
               services/
          policy + typed actions
                    |
          +---------+----------+
          v                    v
   auth/cookie_login.py   web/actions/*.py
      CookieOnlyVkApi       typed al_*.php
          |                    adapters
          +---------+----------+
                    v
       curl_cffi Session + cookies
                    |
                    v
                vk.ru web
```

### 4.1 Модули

```text
src/vk_ai/
├── auth/
│   ├── cookie_login.py    # vk_api adapter; token stage disabled
│   ├── cookie_store.py    # secure jconfig-compatible storage
│   ├── manager.py         # login/status/clear
│   └── models.py
├── profiles/
│   ├── manager.py
│   ├── models.py
│   └── locks.py
├── web/
│   ├── client.py          # authenticated same-origin HTTP client
│   ├── response.py        # VK al-response parser
│   └── actions/           # one typed adapter per supported action
├── services/
├── commands/
└── mcp_server/
```

### 4.2 Правила слоёв

1. Только `auth/cookie_login.py` импортирует private members `vk_api`.
2. `web/client.py` получает готовую cookie session и не знает login/password.
3. `services/` не импортирует Typer, Rich, MCP или `requests`.
4. CLI/MCP не получают cookie values, raw HTML или arbitrary endpoint access.
5. Write action не повторяется после начала mutation.
6. Один profile lock удерживается на время login или action.

## 5. Профили и секреты

```text
<platform app data>/vk-ai-cli-mcp/
└── profiles/<slug>/
    ├── profile.json       # login hint, timestamps; mode 0600
    ├── cookies.json       # jconfig-compatible cookie list; mode 0600
    └── profile.lock
```

- Slug не может содержать path separators или `..`.
- Login hint можно хранить, пароль — никогда.
- Cookie file не экспортируется и не печатается.
- `auth clear` удаляет только локальную cookie session; завершение всех серверных VK sessions не
  автоматизируется.
- Profile removal требует `--yes` или interactive confirmation.

## 6. Auth API

```python
class CookieAuthManager:
    def login(
        self,
        profile: str,
        login: str,
        password: SecretStr,
        otp_provider: Callable[[], str],
        captcha_provider: Callable[[str], str],
    ) -> AuthStatus: ...

    def status(self, profile: str) -> AuthStatus: ...
    def clear(self, profile: str) -> None: ...
```

Состояния: `authenticated`, `logged_out`, `challenge_required`, `rate_limited`, `blocked`,
`unknown`.

`CookieOnlyVkApi` является минимальным compatibility boundary. При изменении private API библиотеки
ломается один модуль, а не весь проект.

## 7. HTTP web client

`VKWebClient` принимает cookie jar из профиля и разрешает только HTTPS hosts из allowlist:

- `vk.ru`, `www.vk.ru`, `api.vk.ru`, `login.vk.ru`;
- временно `vk.com`, `www.vk.com` на период миграции домена.

Redirect на другой registrable domain является ошибкой. Client использует `curl_cffi` с одним
стабильным Chrome-совместимым TLS/JA3 и HTTP/2-профилем и согласованными headers. Профиль не
ротируется; proxy и внешние captcha-solvers не используются. GET/HEAD могут быть повторены только
при transport error, POST/write не повторяются.

Raw request method остаётся internal. Public actions задают:

- exact path и HTTP method;
- обязательные form fields;
- parser;
- precondition/postcondition;
- read/write classification;
- redaction fields.

## 8. CLI vertical slice v0.1

```text
vk-ai profile create|list|show|remove
vk-ai auth login|status|clear
vk-ai doctor
```

`auth login`:

- запрашивает login, password и OTP через TTY;
- не принимает password/cookies/token в argv;
- требует acknowledgement риска перед первым входом;
- не повторяет запрос автоматически;
- печатает только status/profile, не cookies.

После auth используются typed actions над HTML-формами мобильной web-версии: сообщения, стена,
реакции, входящие заявки в друзья и членство в группах. Динамические hidden/hash-поля извлекаются
из целевой страницы и не экспортируются из web adapter. Write-запрос не повторяется; после mutation
проверяется postcondition, а недоказанный результат возвращается как `outcome_unknown`.

Без учётных данных дополнительно реализованы безопасно подтверждаемые контракты:

- `account whoami` через JSON `feed2.php` (`user.id > 0` означает активную web-сессию);
- `audio list|search|albums|track|post|popular` через актуальный `vk_api.audio`;
- bootstrap `VkAudio.users.get` заменён локальным уже определённым owner ID, официальный API не
  вызывается;
- read-only MCP tools для profiles/status/whoami/audio, без login, cookies, URL потоков и raw HTTP;
- read-only social tools для messages/wall/reactions/friends/groups;
- write social tools только при `mcp serve --allow-write` и только после `confirm=true`.

## 9. MCP policy

- `auth login` не экспортируется в MCP: секреты вводятся только локально через TTY.
- `auth status` может быть read-only tool без cookie details.
- Read actions включены по умолчанию.
- Write actions требуют server flag `--allow-write` и `confirm=true`.
- Arbitrary endpoint, headers, cookies, raw response и JavaScript отсутствуют.

## 10. Тестирование

CI не обращается к VK. Обязательны:

- cookie-only subclass не вызывает token stage;
- fake `vk_api` login с password/OTP/captcha callbacks;
- cookie persistence и permissions;
- login/password/OTP отсутствуют в logs/errors/repr;
- profile lock and path traversal tests;
- status с valid/invalid fake session;
- no retry on Flood Control;
- same-origin redirect enforcement;
- CLI stdout purity и отсутствие secret argv options.

Live smoke выполняется отдельно на собственном тестовом аккаунте и никогда не входит в CI.

## 11. Definition of Done первого vertical slice

- Пакет устанавливается на Python 3.12–3.14.
- Профиль создаётся вне репозитория с безопасными permissions.
- `auth login` получает cookie session без browser и без API token stage.
- Повторный `auth status` использует сохранённые cookies без пароля.
- Flood/challenge/invalid password имеют понятные sanitized ошибки.
- `auth clear` удаляет локальную сессию.
- CLI и unit tests проходят; реальный VK не вызывается в tests.
- README объясняет неофициальность, риск блокировки и отсутствие массовых сценариев.

## 12. Источники

- [`python273/vk_api`](https://github.com/python273/vk_api)
- [`vk_api` cookie login implementation](https://github.com/python273/vk_api/blob/master/vk_api/vk_api.py)
- [`vk_api` 11.10.1 on PyPI](https://pypi.org/project/vk-api/11.10.1/)
- [Current Flood Control report](https://github.com/python273/vk_api/issues/548)
- [`vk_api` private web audio adapter](https://github.com/python273/vk_api/blob/master/vk_api/audio.py)
- [Official Model Context Protocol Python SDK](https://github.com/modelcontextprotocol/python-sdk)
