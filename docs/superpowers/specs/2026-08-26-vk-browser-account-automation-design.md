# vk-ai-cli-mcp — browser-first дизайн-спецификация

- **Дата:** 2026-08-26
- **Статус:** заменена cookie-first HTTP спецификацией, не реализовывать
- **Актуальная спецификация:**
  [`2026-08-26-vk-cookie-session-automation-design.md`](2026-08-26-vk-cookie-session-automation-design.md)
- **Заменяет:** `2026-08-26-vk-ai-cli-mcp-design.md`
- **Язык кода, README, сообщений, docstrings и новых технических документов:** английский
- **Язык этой согласующей спецификации и связанного implementation plan:** русский

## 1. Решение

`vk-ai-cli-mcp` управляет принадлежащим пользователю аккаунтом VK через настоящую веб-версию VK в
отдельном постоянном профиле Chromium/Chrome. Пользователь один раз вручную входит в открытом
браузере, включая пароль, VK ID, 2FA и возможную проверку. После этого CLI и MCP вызывают
высокоуровневые действия, которые выполняются через DOM веб-интерфейса.

Основной путь **не использует**:

- приложение из VK Developers;
- `client_id`, `client_secret` или OAuth scopes;
- токен чужого или официального клиента;
- direct/password grant;
- приватные HTTP endpoints веб- или мобильного клиента;
- импорт логина и пароля в программу;
- подмену fingerprint, stealth-плагины, ротацию прокси или обход captcha.

Это принципиально другая архитектура, чем в заменённой спецификации. `api.vk.com` может появиться в
будущем только как явно включаемый дополнительный backend для разрешённых официальных сценариев. Он
не является условием работы browser backend и не может незаметно подменять его.

## 2. Что означает «как VK в браузере»

Целевое свойство подтверждается одновременно четырьмя условиями:

1. VK видит обычную браузерную сессию на `vk.com`/`vk.ru`, созданную интерактивным входом
   пользователя.
2. Сессия хранится в dedicated user data directory реального браузера, а не в самодельном JSON с
   access token.
3. Действия выполняются кликами, вводом и чтением доступного пользователю интерфейса.
4. При 2FA, captcha, подтверждении устройства, изменении соглашения или другом challenge управление
   возвращается человеку в headed browser. Софт не пытается обходить challenge.

Browser automation не превращается в официальный API и не даёт гарантии от ограничений или
блокировки аккаунта. Она лишь соответствует требуемой модели входа и позволяет выполнять те
действия, которые доступны этому аккаунту в веб-интерфейсе.

## 3. Результаты исследования готовых решений

### 3.1 Playwright — основа

Playwright Python 1.62.0 является актуальной версией на дату исследования. Его
`launch_persistent_context(user_data_dir=...)` запускает браузер с постоянными cookies и local
storage. Документация отдельно предупреждает, что:

- один user data directory нельзя одновременно открыть в двух browser instances;
- основной профиль обычного Chrome нельзя надёжно автоматизировать;
- для автоматизации нужен отдельный каталог профиля;
- файлы authenticated state позволяют выдать себя за пользователя и не должны попадать в git или
  артефакты.

Это ровно нужная модель для продукта: отдельный профиль на каждый VK-аккаунт, межпроцессный lock и
ручной первый вход.

### 3.2 Playwright MCP — референс управления профилем, не готовый продукт

Официальный Playwright MCP уже умеет постоянный профиль, `--user-data-dir` и подключение к
существующему Chrome через extension. Его нельзя просто выдать AI-агенту вместо этого проекта:

- он предоставляет низкоуровневые `goto/click/fill`, а не стабильные VK-действия;
- у него нет VK-specific preconditions, postconditions, rate limits и нормализованных результатов;
- широкий browser tool даёт MCP-клиенту лишний доступ к странице и сессионным данным.

Мы повторяем удачные идеи управления persistent profile и single-writer lock, но наружу отдаём
узкие VK-specific tools.

### 3.3 Browser Use — исследовательский ориентир

Browser Use подтверждает рабочую модель «войти один раз, затем повторно использовать browser
profile». LLM-driven browser agent полезен как возможный будущий fallback для меняющегося UI, но не
как ядро v0.1:

- результат недетерминирован;
- выше риск ошибочного write-действия;
- cloud profile означает передачу bearer-сессии третьей стороне;
- stealth и proxy rotation противоречат выбранным ограничениям.

В v0.1 нет зависимости от Browser Use и нет загрузки профиля в облако.

### 3.4 `python273/vk_api` и VKBottle — не подходят для требуемого входа

`vk_api` хранит cookies и токены, но получает токен для заданного `app_id` и работает прежде всего
через VK API. Это всё ещё модель приложения, от которой владелец проекта хочет отказаться.

VKBottle прямо называет автоматизацию пользователя userbot-сценарием и предупреждает о запрете
автоматизированных скриптов правилами VK. Эти проекты полезны как каталог предметных операций и
ошибок, но не как auth/runtime foundation.

### 3.5 Perfect.Studio — продуктовый, но не технический ориентир

Документация VKTalker/VKAccountsManager показывает:

- импорт строк `login:password[:proxy...]`;
- отдельное получение `access_token`;
- настройки proxy, user-agent, captcha services и App token;
- профили аккаунтов, задачи, расписание, журналы и ручные окна для challenge;
- набор предметных действий над сообщениями, друзьями, сообществами и профилем.

Следовательно, старые продукты не подтверждают browser-login подход. Из них берём только полезные
продуктовые идеи: named accounts, очередь задач, строгая привязка одной сессии к одному профилю,
журнал результата и human handoff.

## 4. Условия использования и границы продукта

Правила VK, процитированные в документации VKBottle со ссылкой на VK, запрещают без специального
разрешения автоматизированные скрипты для взаимодействия с сайтом. Поэтому:

- README и `auth login` показывают явное предупреждение до первого использования;
- пользователь отвечает за наличие разрешения VK и за действия своего аккаунта;
- продукт не обещает «безопасность от бана»;
- нет массовой регистрации, прогрева, фарма, рассылок по спискам, накрутки, спама, инвайтинга,
  автоматической отправки жалоб или обхода лимитов;
- нет captcha solving, SMS activation services, proxy rotation, fingerprint spoofing и stealth;
- нет управления чужими аккаунтами или импорта баз `login:password`;
- финансовые действия, покупка подарков, смена пароля, отключение 2FA, удаление аккаунта и изменение
  критичных security settings не автоматизируются;
- любой challenge требует видимого браузера и ручного решения владельцем аккаунта.

Техническая возможность кликнуть элемент не делает действие частью поддерживаемого продукта.

## 5. Цели v0.1

Один Python-пакет и одна команда `vk-ai`, пригодные для человека, shell scripts и MCP-клиентов.

Обязательные возможности:

- создать несколько именованных локальных browser profiles;
- открыть headed browser и вручную войти в VK;
- проверить, какой VK-пользователь авторизован;
- открыть браузер для ручного продолжения при неподдержанном действии или challenge;
- выполнять common read/write actions через service layer;
- возвращать стабильные Pydantic-модели, не DOM и не сырой HTML;
- сериализовать операции одного профиля и не портить browser state;
- давать безопасную write-policy для MCP;
- собирать диагностический trace только по явному запросу и с redaction.

## 6. Не-цели v0.1

- Обещание полного покрытия каждого элемента VK в первом релизе.
- Generic remote browser с произвольными `click`, `evaluate` или JavaScript через MCP.
- Официальный VK API backend и VK Developers setup.
- Background daemon, cron scheduler и массовая task queue.
- Запуск нескольких операций одного browser profile параллельно.
- Облачное хранение browser profiles.
- Mobile web, Android/iOS client emulation и private API reverse engineering.
- Стабильная работа без обслуживания после произвольного редизайна VK.

## 7. Архитектура

```text
 CLI commands                  MCP tools
      |                            |
      +------------+---------------+
                   v
             services/
       typed use cases + policy
                   |
                   v
             browser/actions
      precondition -> UI steps -> postcondition
                   |
                   v
              browser/pages
       semantic locators + parsing
                   |
                   v
             BrowserSession
       Playwright persistent context
                   |
                   v
       dedicated Chromium/Chrome profile
                   |
                   v
               vk.com / vk.ru
```

### 7.1 Правила границ

1. `services/` не импортирует Typer, Rich, MCP или конкретные Playwright locators.
2. `commands/` и `mcp_server/tools/` не обращаются к `Page` или `BrowserContext` напрямую.
3. Page objects знают DOM, но не знают CLI/MCP и не принимают продуктовые решения.
4. Action objects содержат mutation workflow и проверки результата, но не форматируют вывод.
5. Profile storage не экспортирует cookies и не читает login/password.
6. Весь browser I/O асинхронный.
7. Для каждого write action обязателен postcondition; «клик прошёл без exception» не считается
   успехом.

### 7.2 Основные компоненты

```text
src/vk_ai/
├── browser/
│   ├── runtime.py          # async_playwright lifecycle
│   ├── session.py          # persistent context, pages, close
│   ├── profiles.py         # named profile metadata and paths
│   ├── locks.py            # one writer per browser profile
│   ├── state.py            # auth/challenge state detection
│   ├── diagnostics.py      # screenshot/trace policy and redaction
│   ├── selectors.py        # versioned semantic locator registry
│   ├── pages/              # login, feed, messages, profile, groups, photos
│   └── actions/            # typed atomic read/write operations
├── services/               # use cases over action protocols
├── models/                 # stable public Pydantic results
├── commands/               # Typer adapters
├── mcp_server/             # MCP adapters and write policy
├── config.py
├── context.py
├── exceptions.py
├── output.py
└── redaction.py
```

## 8. Browser profiles и авторизация

### 8.1 Профиль

Профиль `personal` хранится в platform-specific application data directory:

```text
vk-ai-cli-mcp/
├── config.toml
├── profiles/
│   └── personal/
│       ├── metadata.json       # не секрет: slug, browser, timestamps, expected VK id
│       ├── browser-data/       # cookies, local storage, IndexedDB, browser settings
│       └── profile.lock
└── diagnostics/                # создаётся только по явному запросу
```

Требования:

- директории создаются с mode `0700`, metadata с `0600` на POSIX;
- `browser-data/` и diagnostics никогда не находятся внутри репозитория;
- browser state считается bearer credential целиком;
- нет команды `auth export`;
- удаление профиля требует интерактивного подтверждения или `--yes` и явно сообщает, что локальная
  сессия будет безвозвратно удалена;
- один profile lock охватывает весь lifecycle browser context;
- lock содержит диагностические PID/start time, но stale lock снимается только после проверки PID.

### 8.2 Первый вход

`vk-ai auth login --profile personal`:

1. Создаёт/блокирует dedicated profile.
2. Запускает headed Chromium/Chrome без stealth flags и без подмены user-agent.
3. Открывает канонический `https://vk.com/`.
4. Пользователь сам вводит логин, пароль, passkey, OTP и captcha.
5. Программа ждёт authenticated marker либо завершения timeout.
6. После входа читает только публично видимые в UI собственные `user_id`, имя и profile URL.
7. Показывает найденную identity и просит подтвердить привязку при первом входе.
8. Корректно закрывает context, чтобы browser state был записан.

Программа не перехватывает ввод login/password и не логирует network requests страницы входа.

### 8.3 Повторный запуск

Перед каждой операцией `BrowserSession` определяет одно из состояний:

- `authenticated(identity)`;
- `logged_out`;
- `challenge_required(kind, url)`;
- `account_blocked(details)`;
- `unknown(page_url, diagnostic_id)`.

Для последних четырёх состояний write action не выполняется. CLI сообщает команду для headed
handoff; MCP возвращает structured error `human_action_required`.

### 8.4 Headed/headless

- Первый вход всегда headed.
- По умолчанию обычные операции тоже headed: это наиболее близко к обычному браузеру и проще для
  human handoff.
- `headless=true` разрешается только явной настройкой и не обещает эквивалентность с headed session.
- При challenge headless session закрывается, затем пользователь запускает `auth open` headed.
- Нельзя одновременно открывать один профиль в headed и headless режимах.

## 9. Browser runtime

Поддерживаемые browser engines v0.1:

1. bundled Playwright Chromium — воспроизводимый default;
2. установленный stable Chrome/Chromium через явный `browser.channel` или `executable_path`.

Нельзя использовать основной everyday Chrome profile. `doctor` проверяет:

- Python package Playwright;
- наличие выбранного browser executable;
- возможность запустить временный context;
- write permissions к app data;
- display availability для headed mode;
- отсутствие занятого profile lock;
- доступность `https://vk.com/` без выполнения login.

Установка browser binary отдельна от установки wheel:

```bash
vk-ai browser install
# internally: python -m playwright install chromium
```

Системные зависимости Linux не устанавливаются автоматически с root-правами; `doctor` печатает
точную команду, которую пользователь может выполнить сам.

## 10. Locator и action contracts

### 10.1 Locators

Порядок предпочтения:

1. доступные role/name/label;
2. стабильный URL и route state;
3. `data-testid` или другой явно стабильный атрибут;
4. видимый текст с локализациями `ru`/`en`;
5. versioned CSS fallback как последний вариант.

Запрещены длинные generated class chains и XPath по позиции элемента. Каждый fallback имеет имя,
комментарий о странице и fixture test.

```python
@dataclass(frozen=True, slots=True)
class LocatorSpec:
    name: str
    roles: tuple[RoleLocator, ...]
    test_ids: tuple[str, ...] = ()
    text_variants: tuple[str, ...] = ()
    css_fallbacks: tuple[str, ...] = ()
```

### 10.2 Atomic action

```python
class BrowserAction[ParamsT, ResultT](Protocol):
    access: Literal["read", "write", "sensitive"]
    async def run(self, session: BrowserSession, params: ParamsT) -> ResultT: ...
```

Каждое действие выполняет:

1. auth state check;
2. identity check против profile metadata;
3. переход по canonical URL;
4. precondition и проверку target;
5. минимальный набор UI steps;
6. ожидание конкретного UI/network-settled результата;
7. postcondition;
8. нормализацию результата;
9. audit event без секретов и содержимого личных сообщений по умолчанию.

Write actions не повторяются автоматически после неопределённого исхода. Если timeout возник после
клика Submit, action сначала проверяет postcondition. Если результат невозможно определить,
возвращается `outcome_unknown`, чтобы вызывающий не создал дубликат.

## 11. Поддерживаемые действия

### 11.1 v0.1 обязательный vertical slice

| Область | Read | Write |
|---|---|---|
| Session | current identity, auth status | open/login/logout browser session |
| Users | open/resolve profile, read visible summary | — |
| Feed | read visible feed cards | — |
| Messages | list conversations, read recent messages | send text to existing conversation |
| Wall | read visible posts | create own text post, delete own post |
| Reactions | inspect own reaction state | like/unlike one explicit object |
| Friends | list incoming/outgoing requests | accept/decline one explicit request |
| Groups | read membership and group summary | join/leave one explicit group |

Все targets задаются явным URL/ID и повторно подтверждаются по странице. «Отправить всем из списка»
не является atomic action.

### 11.2 Последующее расширение обычных действий

После стабилизации vertical slice тем же action contract добавляются:

- comments and replies;
- repost one explicit post;
- dialogs: attachments, mark read/unread, archive/mute where UI supports it;
- profile status and non-security profile fields;
- photos and albums, including uploads;
- community creation and non-security administration;
- bookmarks and notifications;
- privacy fields с preview + explicit confirmation;
- video operations, если доступны в web UI.

Цель — широкое покрытие обычного интерфейса, но capability считается поддерживаемой только после
наличия typed action, fixture test, live smoke checklist и postcondition.

### 11.3 Manual fallback

`vk-ai browser open [URL] --profile personal` открывает dedicated profile для ручного действия. Это
не generic automation tool и не экспортируется в MCP как `click/eval`. Команда нужна, чтобы любое
ещё не типизированное действие оставалось доступно владельцу в той же сессии.

## 12. Service layer

Services работают поверх протоколов actions и возвращают стабильные Pydantic-модели:

- `SessionService`;
- `UserService`;
- `FeedService`;
- `MessageService`;
- `WallService`;
- `ReactionService`;
- `FriendService`;
- `GroupService`.

Service layer отвечает за:

- валидацию URL/ID и лимитов;
- write policy;
- idempotency keys внутри процесса;
- ограничение размера результата;
- redaction;
- преобразование browser exceptions в public errors.

Он не знает конкретных selectors и не возвращает `Page`, `Locator`, HTML, cookies или request
headers.

## 13. CLI

```text
vk-ai
├── auth
│   ├── login
│   ├── status
│   ├── open
│   └── logout
├── profile
│   ├── create
│   ├── list
│   ├── show
│   └── remove
├── browser
│   ├── install
│   └── open
├── users get
├── feed list
├── messages list|history|send
├── wall list|post|delete
├── reactions like|unlike
├── friends requests|accept|decline
├── groups get|join|leave
├── doctor
└── mcp
```

Глобальные опции:

```text
--profile TEXT
--output table|json|jsonl
--headless / --headed
--timeout FLOAT
--trace-on-error
--verbose
```

Токены, cookies, login и password не принимаются через argv, env или stdin.

## 14. MCP

MCP tools являются узкими адаптерами над теми же services. Они не предоставляют:

- raw browser page;
- arbitrary navigation;
- arbitrary selectors/click/fill;
- JavaScript evaluation;
- cookies, local storage, HTML или network logs.

Политика:

- read tools доступны по умолчанию;
- write tools регистрируются только с `vk-ai mcp --allow-write`;
- каждый write tool требует `confirm: true` и возвращает target preview при `confirm: false`;
- sensitive actions в MCP отсутствуют;
- один MCP server использует один default profile, если profile явно не передан;
- операции одного профиля сериализуются тем же lock;
- tool annotations являются подсказками, enforcement находится в service layer.

Пример tools:

```text
vk_session_status
vk_users_get
vk_feed_list
vk_messages_list
vk_messages_history
vk_messages_send
vk_wall_list
vk_wall_post
vk_wall_delete
vk_reactions_set
vk_friends_requests
vk_friends_respond
vk_groups_get
vk_groups_membership_set
```

## 15. Конфигурация

```toml
default_profile = "personal"
output = "table"
timeout = 30.0
trace_on_error = false

[browser]
engine = "chromium"
channel = ""
executable_path = ""
headless = false
locale = "ru-RU"
timezone_id = "Etc/UTC"
viewport_width = 1440
viewport_height = 900

[limits]
read_actions_per_minute = 20
write_actions_per_minute = 5
min_write_interval_seconds = 3.0
max_result_items = 100

[mcp]
allow_write = false
max_result_items = 50
```

Не переопределяем timezone, locale, viewport или user-agent случайными значениями между сессиями.
Consistency важнее попыток скрыть автоматизацию.

Порядок приоритетов: CLI flags > environment для несекретных настроек > config file > defaults.
Разрешённые env vars начинаются с `VK_AI_`; auth data в env не поддерживается.

## 16. Ошибки и коды выхода

Public error types:

- `configuration_error`;
- `browser_not_installed`;
- `browser_launch_failed`;
- `profile_locked`;
- `not_authenticated`;
- `identity_mismatch`;
- `human_action_required`;
- `account_restricted`;
- `navigation_failed`;
- `selector_not_found`;
- `ui_changed`;
- `target_not_found`;
- `action_not_allowed`;
- `rate_limited`;
- `outcome_unknown`;
- `result_parse_failed`.

Exit codes:

| Code | Meaning |
|---:|---|
| 0 | success |
| 2 | invalid CLI input |
| 3 | configuration/profile error |
| 4 | browser/runtime error |
| 5 | auth or human action required |
| 6 | VK page/target error |
| 7 | policy/rate limit denied |
| 8 | outcome unknown |

Error details содержат action name, sanitized URL, locator semantic name и diagnostic ID. Они не
содержат cookies, storage state, login form values, message bodies или полный HTML.

## 17. Диагностика и privacy

- Обычный лог содержит timestamps, profile slug, action, target ID, duration, outcome.
- Текст личных сообщений и черновики постов по умолчанию не логируются.
- Screenshot/trace/HAR выключены по умолчанию.
- `--trace-on-error` пишет локальный artifact с явным предупреждением о возможных персональных
  данных.
- Tracing не включается на login/VK ID pages.
- HAR с cookies и Authorization headers не создаётся.
- Диагностические файлы получают `0600`, TTL и команду `vk-ai diagnostics purge`.
- MCP stdio никогда не пишет пользовательские логи в stdout.

## 18. Тестирование

### 18.1 CI

CI никогда не логинится в VK и не использует реальный аккаунт. Обязательны:

- unit tests profiles, locks, config, redaction, policies and parsers;
- Playwright component tests против локальных sanitized HTML fixtures;
- route-driven tests для authenticated/logged-out/challenge/blocked states;
- contract tests каждого locator fallback на `ru` и `en` fixtures;
- action tests precondition/postcondition/idempotency/outcome-unknown;
- CLI tests с fake action backend;
- MCP tests с fake services;
- secret scan: fixtures и snapshots не содержат `remixsid`, cookies, телефонов, email или реальных
  message bodies.

### 18.2 Manual live smoke

Live smoke запускается разработчиком явно на отдельном тестовом аккаунте:

```bash
VK_AI_LIVE_TESTS=1 uv run pytest -m live_vk
```

Он не входит в CI, не выполняет mass actions и по умолчанию read-only. Write smoke имеет отдельный
flag, уникальный marker и cleanup только для созданного тестом объекта.

### 18.3 Selector maintenance

При `ui_changed`:

1. сохранить только redacted accessibility snapshot;
2. воспроизвести вручную в dedicated test profile;
3. обновить named locator;
4. добавить fixture regression;
5. проверить обе локализации;
6. выпустить patch release.

## 19. Packaging и эксплуатация

- Python `>=3.12`;
- `playwright>=1.62,<2`;
- Typer, Rich, Pydantic v2, platformdirs, filelock, MCP v2;
- browser binary не упаковывается в wheel;
- после установки пользователь выполняет `vk-ai browser install`;
- Docker image не является основным способом запуска, потому что first login и human challenge
  требуют GUI и persistent volume;
- если Docker добавляется, он не содержит предзалогиненный профиль и требует внешний persistent
  volume плюс безопасный display/VNC setup.

## 20. Definition of Done v0.1

- Нет обязательного VK Developers app, `client_id`, user token или password grant.
- `auth login` создаёт dedicated profile и принимает вход только в видимом браузере.
- Повторная команда использует ту же browser session state.
- Один profile нельзя испортить параллельными процессами.
- Identity mismatch блокирует write.
- Реализован vertical slice из раздела 11.1.
- Каждый write action имеет проверенный postcondition и outcome-unknown path.
- MCP не раскрывает generic browser primitives и по умолчанию read-only.
- Captcha/2FA/challenge всегда передаются пользователю.
- Нет stealth, private API, token extraction, proxy rotation и mass-action workflows.
- CI полностью работает на fixtures; live VK не вызывается.
- README честно описывает ограничения правил VK и риск аккаунта.
- Ruff, mypy strict, pytest и package build проходят.

## 21. Follow-ups

После v0.1, отдельными решениями:

- расширение typed action coverage из раздела 11.2;
- локальный long-lived browser broker для снижения startup latency;
- declarative single-account workflows с preview, bounded loops и approval gates;
- read-only LLM locator recovery с обязательным human confirmation перед write;
- подключение к существующему браузеру через extension;
- официальный VK API backend для разрешённых задач сообщества;
- selector health checks на отдельном тестовом аккаунте.

Ни один follow-up не отменяет product boundaries из раздела 4.

## 22. Источники

- [Playwright Python authentication and storage state](https://playwright.dev/python/docs/auth)
- [Playwright persistent browser context](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch-persistent-context)
- [Playwright Python on PyPI](https://pypi.org/project/playwright/)
- [Official Playwright MCP persistent profiles](https://github.com/microsoft/playwright-mcp#user-profile)
- [Browser Use repository](https://github.com/browser-use/browser-use)
- [`python273/vk_api` repository](https://github.com/python273/vk_api)
- [VKBottle userbot warning](https://vkbottle.readthedocs.io/ru/latest/high-level/user/)
- [Perfect.Studio VKTalker account import](https://perfect.studio/docs/VKTalker/add-accounts)
- [Perfect.Studio VKTalker access token setup](https://perfect.studio/docs/VKTalker/vktalker-acess-token)
- [Perfect.Studio VKAccountsManager documentation](https://perfect.studio/docs/VKAccountsManager)
