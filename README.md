# vk-ai-cli-mcp

[![CI](https://github.com/stufently/vk-ai-cli-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/stufently/vk-ai-cli-mcp/actions/workflows/ci.yml)

Неофициальный CLI и MCP-сервер для автоматизации **собственного** аккаунта VK через обычную
web-сессию. Программа входит в VK по HTTP, сохраняет cookies и не требует:

- приложения в VK Developers;
- OAuth-токена Desktop app;
- Playwright, Selenium или постоянно запущенного браузера. HTTP-транспорт использует стабильный
  Chrome-совместимый TLS/HTTP2-профиль; VK всё равно может потребовать одноразовый anti-bot
  challenge вручную.

Проект находится на стадии pre-alpha. Реализованы авторизация, локальные профили, определение ID
аккаунта, аудио и typed базовые действия с сообщениями, стеной, реакциями, друзьями и группами.

## Что уже работает

- Вход по телефону или email и паролю.
- Интерактивный ввод OTP-кода, обычной captcha и нового VK ID anti-bot challenge.
- Сохранение и повторное использование cookie-сессии.
- Стабильная идентичность устройства на профиль: VK видит одно и то же устройство, а не новое
  при каждом входе.
- Тихое продление сессии без повторного ввода пароля (`vk-ai session ensure`).
- Экспоненциальная пауза после проверки VK вместо немедленного повтора.
- Безопасный импорт JSON-экспорта cookies из уже авторизованного браузера.
- Проверка состояния сессии и определение ID текущего пользователя.
- Просмотр, поиск и получение метаданных аудио через web endpoints VK.
- Получение аудио из конкретного поста.
- Typed read-only MCP tools и отдельно включаемые write tools для AI-клиентов.
- Несколько независимых локальных профилей.
- Сообщения: список диалогов, история и отправка одного текста одному адресату.
- Стена: чтение, публикация на своей стене и удаление собственной записи.
- Реакции: чтение и установка like-state одного поста.
- Входящие заявки в друзья: список, принятие и отклонение.
- Группы: чтение membership-state, вступление и выход.

Социальные действия используют HTML-формы мобильной web-версии VK и их динамические CSRF/hash
поля. Это private web protocol: после обновлений VK соответствующий адаптер может потребовать
обновления.

## Важное предупреждение

Это неофициальная автоматизация web-интерфейса. VK может изменить протокол входа или private
endpoints, запросить дополнительную проверку, ограничить частоту запросов или временно ограничить
аккаунт.

Для первого теста рекомендуется отдельный принадлежащий вам аккаунт. Программа не занимается
автоматическим решением captcha, ротацией proxy, массовыми сообщениями или автоматизацией чужих
аккаунтов. Browser-like транспорт уменьшает различия с обычным браузером, но не обходит проверки
аккаунта, репутации IP и поведенческие ограничения VK.

Cookies являются полноценными учётными данными. Никому не отправляйте `cookies.json`, пароль,
OTP-коды или ответы captcha.

## Требования

- Windows, Linux или macOS.
- Python 3.12 или новее.
- [Git](https://git-scm.com/).
- [uv](https://docs.astral.sh/uv/).

Проверка установки:

```console
git --version
uv --version
```

## Установка для тестирования

Клонируйте репозиторий и установите зафиксированные зависимости:

```console
git clone https://github.com/stufently/vk-ai-cli-mcp.git
cd vk-ai-cli-mcp
uv sync --frozen
uv run vk-ai doctor
```

Команда `doctor` должна показать версию программы, каталог данных и установленную версию
`vk-api` без значения `error`.

Для безопасного диагностического отчёта без абсолютного пути к каталогу данных:

```console
uv run vk-ai doctor --json
```

Обновление уже клонированного репозитория:

```console
git pull --ff-only
uv sync --frozen
```

Встроенная справка всегда отражает доступные в установленной версии параметры:

```console
uv run vk-ai --help
uv run vk-ai audio --help
uv run vk-ai audio search --help
```

## Быстрый старт

### 1. Создайте локальный профиль

`personal` — произвольное локальное имя. Телефон или email сохраняется только как подсказка для
следующего входа.

```console
uv run vk-ai profile create personal --login "+79990000000"
```

Если не хотите сохранять login hint:

```console
uv run vk-ai profile create personal
```

В этом случае введённый позже в `auth login` телефон или email также не записывается в профиль.
Сохранение и последующее обновление подсказки включается только созданием профиля с `--login`.

Посмотреть созданные профили:

```console
uv run vk-ai profile list
uv run vk-ai profile show personal
```

### 2. Выполните вход

```console
uv run vk-ai auth login personal
```

По умолчанию используется `--method auto`. Команда проверяет сохранённую cookie-сессию, при её
отсутствии делает ровно одну попытку входа по логину и паролю, а при безопасной ошибке авторизации
автоматически переключается на подтверждение по QR. Повторных попыток с паролем нет.

Доступные стратегии можно выбрать явно:

```console
# Автоматический порядок: сохранённая сессия → password → QR
uv run vk-ai auth login personal --method auto

# Только QR: логин и пароль не нужны
uv run vk-ai auth login personal --method qr

# Только прежний HTTP password-login, без fallback
uv run vk-ai auth login personal --method password
```

При QR-входе CLI печатает QR-код и исходную ссылку, затем до трёх минут ждёт подтверждения в
мобильном приложении VK. Если VK запросит дополнительный код, CLI предложит его ввести. Браузер на
машине с CLI не запускается; полученная web-cookie-сессия сохраняется в выбранный профиль.
Подтверждайте именно тот аккаунт, которому принадлежит профиль: после первого успешного входа CLI
не позволит незаметно заменить его другим VK ID.

Если все способы входа отклонены, но в обычном браузере уже есть рабочая сессия, экспортируйте её
cookies в JSON-файл на той же машине и выполните:

```console
uv run vk-ai auth import-cookies personal --file /secure/path/vk-cookies.json
uv run vk-ai account whoami personal
```

Импортер принимает распространённые JSON-форматы:

- массив объектов cookies;
- объект с полем `cookies`, включая Playwright storage state и внутренний формат проекта.

У каждой записи должны быть как минимум строки `name`, `value`, `domain`; `path` по умолчанию `/`.
Импортируются только cookies доменов VK, а файл обязан содержать `remixsid` или `remixsid6`.
Значения нельзя передавать прямо в аргументах CLI. Команда атомарно сохраняет их с правами `0600`
и по умолчанию сразу проверяет сессию через VK.

Если в профиле уже есть сессия, её замена должна быть явной:

```console
uv run vk-ai auth import-cookies personal --file /secure/path/vk-cookies.json --replace
```

`--no-check` разрешает только офлайн-подготовку профиля; перед write-командами всё равно выполните
`auth status` и `account whoami`. После успешного импорта безопасно удалите исходный экспорт: это
полноценные учётные данные. Не присылайте файл тестировщику, разработчику или в баг-репорт.

VK может привязывать сессию к сети и устройству. Если импорт на другой машине показывает
`logged_out`, выполните импорт и запуск MCP на компьютере/сервере с рабочей сессией; изменение
User-Agent не исправляет отклонённый сервером `remixsid`.

Во время входа CLI:

1. предупредит о неофициальной автоматизации и спросит подтверждение;
2. в режиме `auto` проверит сохранённую сессию и при необходимости запросит телефон/email и пароль;
3. при ошибке password-login переключится на QR без повторной отправки пароля;
4. в режиме `qr` сразу покажет QR-код и ссылку для подтверждения в мобильном приложении;
5. запросит OTP-код, если VK включил подтверждение входа;
6. при обычной captcha password-flow скачает изображение той же HTTP-сессией во временный файл;
7. при новом VK ID challenge покажет ссылку: откройте её, завершите проверку и вставьте финальный
   URL либо значение `success_token`.

Временное изображение удаляется сразу после ввода. Пароль, OTP, ответ captcha и `success_token` не
сохраняются. Чтобы пропустить только текстовое подтверждение риска при повторном тесте:

```console
uv run vk-ai auth login personal --accept-risk
```

Не запускайте несколько одновременных попыток входа для одного профиля. POST-запросы входа, OTP и
captcha при Flood Control или сетевой ошибке программа не повторяет. Безопасные GET/HEAD могут быть
повторены не более двух раз. Каждый внутренний HTTP-запрос имеет 30-секундный timeout, поэтому
недоступный endpoint не должен оставлять CLI зависшим бессрочно.

### 3. Проверьте сессию

```console
uv run vk-ai auth status personal
uv run vk-ai account whoami personal
```

Ожидаемый результат:

```text
personal: authenticated
personal: VK user 123456789
```

При первой успешной проверке через `account whoami`, аудиокоманды или `session ensure` профиль
закрепляется за обнаруженным VK ID. Если сохранённые cookies позже принадлежат другому аккаунту,
эти команды сообщат об ошибке и сохранят прежнюю привязку. Для другого аккаунта создайте отдельный
локальный профиль.

Для машинной обработки доступен JSON:

```console
uv run vk-ai auth status personal --json
uv run vk-ai account whoami personal --json
```

Пример:

```json
{"profile":"personal","state":"authenticated","detail":null}
```

### 4. Держите сессию живой без ручных шагов

`session ensure` — единственная команда, которая нужна в автоматическом режиме. Она проверяет
сессию, при необходимости продлевает её из сохранённого токена и сообщает, нужен ли человек:

```console
uv run vk-ai session ensure personal
uv run vk-ai session ensure personal --json
```

Коды возврата различают ситуации, чтобы cron мог на них реагировать:

| Код | Значение |
|---|---|
| `0` | Сессия пригодна: `live` (была жива) или `renewed` (продлена автоматически) |
| `10` | VK запросил проверку. URL — в выводе; подтвердите и запустите снова |
| `11` | Продлить нельзя, нужен разовый вход по QR |
| `12` | VK временно недоступен или профиль занят другой операцией. Повторить позже; входить заново не нужно |
| `1` | Любая другая ошибка (например, профиля нет). С `--json` она тоже печатается JSON со `stage: "error"` |

Коды `10`–`12` намеренно не пересекаются с `2`, которым CLI отвечает на ошибку в аргументах:
опечатка в команде не должна выглядеть как «подтвердите вход в телефоне».

Ответы HTTP `408`, `429` и `5xx` при проверке или продлении сессии относятся к временной
недоступности (код `12`, статус `unavailable` в MCP). Сохранённые cookies и токен продления
сохраняются; запрос продления автоматически не повторяется.

Пример записи в cron, которая поддерживает сессию сама:

```cron
17 */6 * * * cd /path/to/vk-ai-cli-mcp && uv run vk-ai session ensure personal --json >> ~/.local/share/vk-ai-cli-mcp/keepalive.log 2>&1
```

Сессия VK живёт долго, пока ей пользуются, поэтому регулярный `session ensure` обычно избавляет
от повторных входов вообще.

## Работа с аудио

Все команды используют сохранённую cookie-сессию. По умолчанию выводятся только метаданные без URL
аудиопотока.

### Список аудио текущего пользователя

```console
uv run vk-ai audio list personal
uv run vk-ai audio list personal --limit 50 --offset 0
```

Список аудио другого пользователя или сообщества, если он доступен аккаунту:

```console
uv run vk-ai audio list personal --owner-id 123456789
uv run vk-ai audio list personal --owner-id -123456789
```

### Поиск

```console
uv run vk-ai audio search personal "исполнитель или название"
uv run vk-ai audio search personal "исполнитель" --limit 10 --json
```

### Альбомы

```console
uv run vk-ai audio albums personal
uv run vk-ai audio albums personal --owner-id 123456789
```

### Конкретный трек

В VK аудио идентифицируется парой `OWNER_ID` и `AUDIO_ID`:

```console
uv run vk-ai audio track personal --owner-id 123456789 --audio-id 987654321
uv run vk-ai audio track personal --owner-id -123456789 --audio-id 987654321
```

Обе части также показываются в первом столбце результатов `audio list` и `audio search` в формате
`OWNER_ID_AUDIO_ID`. Отрицательный owner ID обозначает сообщество. ID собственного аккаунта можно
получить через `account whoami`.

### Аудио из поста

Для поста пользователя:

```console
uv run vk-ai audio post personal 123456789 42
```

Для поста сообщества owner ID отрицательный. Маркер `--` завершает разбор CLI-опций:

```console
uv run vk-ai audio post personal -- -123456789 42
```

Например, для URL `https://vk.ru/wall-123456789_42` owner ID равен `-123456789`, а post ID — `42`.

### Популярное аудио

```console
uv run vk-ai audio popular personal
uv run vk-ai audio popular personal --limit 10 --offset 10
```

### Получение URL аудиопотока

Только локальный CLI может показать URL после явного флага:

```console
uv run vk-ai audio track personal --owner-id 123456789 --audio-id 987654321 --include-url
uv run vk-ai audio search personal "название" --include-url --json
```

MCP-сервер URL аудиопотоков никогда не возвращает.

## Базовые действия аккаунта

Все write-команды работают только с одним явно указанным объектом и перед изменением спрашивают
подтверждение. `--yes` предназначен для уже подтверждённого автоматизированного запуска.

Сообщения:

```console
uv run vk-ai messages list personal
uv run vk-ai messages history personal --peer-id 539692719
uv run vk-ai messages send personal --peer-id 539692719 --message "Тест" --yes
```

Стена и реакции:

```console
uv run vk-ai wall list personal
uv run vk-ai wall post personal --message "Тестовая запись" --yes
uv run vk-ai wall delete personal --owner-id 123456789 --post-id 42 --yes
uv run vk-ai reactions get personal --owner-id 123456789 --post-id 42
uv run vk-ai reactions set personal --owner-id 123456789 --post-id 42 --liked --yes
```

Заявки в друзья и группы:

```console
uv run vk-ai friends requests personal
uv run vk-ai friends respond personal --user-id 123456789 --accept --yes
uv run vk-ai groups get personal --group club123456789
uv run vk-ai groups membership personal --group club123456789 --joined --yes
```

Сервис не делает массовых действий, не повторяет write-запрос после сетевой ошибки и возвращает
`outcome unknown`, если VK принял запрос, но postcondition нельзя подтвердить. В таком случае сначала
проверьте состояние вручную или read-командой — не запускайте write повторно вслепую.

## Локальные профили и выход

Список и просмотр:

```console
uv run vk-ai profile list
uv run vk-ai profile show personal
```

Удалить только локальную cookie-сессию, оставив профиль:

```console
uv run vk-ai auth clear personal
uv run vk-ai auth status personal
```

После очистки ожидается состояние `logged_out`. Команда не завершает другие сессии на стороне VK.

Удалить весь локальный профиль вместе с cookies:

```console
uv run vk-ai profile remove personal
```

CLI запросит подтверждение. Для автоматизированного тестового окружения есть `--yes`:

```console
uv run vk-ai profile remove personal --yes
```

## Где хранятся данные

По умолчанию используется системный каталог данных приложения:

- Linux: `~/.local/share/vk-ai-cli-mcp/`
- macOS: `~/Library/Application Support/vk-ai-cli-mcp/`
- Windows: `%LOCALAPPDATA%\vk-ai-cli-mcp\`

Структура одного профиля:

```text
profiles/personal/
├── profile.json
├── cookies.json
├── session.json
├── device.lock
└── profile.lock
```

`profile.json` содержит идентичность устройства профиля (`device`), которая создаётся один раз и
дальше не меняется. `session.json` хранит материал для тихого продления сессии.

На Unix каталог получает права `0700`, а JSON-файлы — `0600`. Пароля, OTP и captcha answer в этих
файлах нет.

Для изолированного теста можно переопределить каталог.

Linux/macOS:

```console
export VK_AI_DATA_DIR=/secure/test/vk-ai-data
uv run vk-ai profile create test
```

PowerShell:

```powershell
$env:VK_AI_DATA_DIR = "C:\secure\test\vk-ai-data"
uv run vk-ai profile create test
```

Используйте одинаковое значение `VK_AI_DATA_DIR` при создании профиля, входе, запуске команд и MCP.

## Прокси

Один фиксированный HTTP(S) или SOCKS5-прокси можно применить ко всем запросам VK через переменные
окружения. Адрес обязательно содержит схему, host и port; логин и пароль задаются отдельно.

Для локального запуска удобнее создать `.env` в корне репозитория. Он автоматически читается
командами `vk-ai`, но не попадает в Git. Скопируйте безопасный шаблон и замените значения:

Linux/macOS:

```console
cp .env.example .env
chmod 600 .env
```

PowerShell:

```powershell
Copy-Item .env.example .env
```

```dotenv
VK_AI_PROXY_URL=socks5h://proxy.example:1080
VK_AI_PROXY_USERNAME=proxy-login
VK_AI_PROXY_PASSWORD=proxy-password
```

Файл ищется в текущем рабочем каталоге. При запуске MCP через приведённый ниже
`uv --directory /absolute/path/vk-ai-cli-mcp` это корень репозитория. Уже экспортированные
переменные имеют приоритет над `.env`; неизвестные приложению ключи из файла не загружаются.

Linux/macOS:

```console
export VK_AI_PROXY_URL="socks5h://proxy.example:1080"
export VK_AI_PROXY_USERNAME="proxy-login"
export VK_AI_PROXY_PASSWORD="proxy-password"
uv run vk-ai doctor
```

PowerShell:

```powershell
$env:VK_AI_PROXY_URL = "socks5h://proxy.example:1080"
$env:VK_AI_PROXY_USERNAME = "proxy-login"
$env:VK_AI_PROXY_PASSWORD = "proxy-password"
uv run vk-ai doctor
```

Поддерживаемые схемы: `http://`, `https://`, `socks5://`, `socks5h://`. Для SOCKS рекомендуется
`socks5h://`: тогда DNS-имя VK разрешает прокси, а не локальная машина. Если прокси не требует
авторизации, не задавайте обе credential-переменные. Нельзя помещать `login:password@` внутрь
`VK_AI_PROXY_URL`.

Один и тот же прокси должен использоваться при `auth login`, импорте/проверке cookies, последующих
CLI-командах и запуске MCP. Смена IP после создания VK-сессии может привести к `logged_out` или
дополнительной проверке. Программа не переключает и не перебирает прокси автоматически.

`doctor` сообщает только `configured`/`not configured`; URL, логин и пароль не выводятся. Не
добавляйте credentials в репозиторий, README, баг-репорт или общедоступный `.env`.

## MCP-сервер

Сначала выполните вход через локальный CLI. Авторизация намеренно не экспортируется в MCP:

```console
uv run vk-ai auth login personal
uv run vk-ai mcp serve
```

`mcp serve` запускает stdio-сервер и ожидает MCP-клиента. Отсутствие обычного текстового интерфейса
после запуска — нормальное поведение.

Пример конфигурации клиента, если репозиторий находится в `/absolute/path/vk-ai-cli-mcp`:

```json
{
  "mcpServers": {
    "vk": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/vk-ai-cli-mcp",
        "run",
        "vk-ai",
        "mcp",
        "serve"
      ]
    }
  }
}
```

GUI-клиент может не видеть `uv` из пользовательского `PATH`. В этом случае укажите в поле
`command` абсолютный путь из `which uv` (Linux/macOS) или `where.exe uv` (Windows). Путь к
репозиторию в `args` также должен быть абсолютным.

Если используется отдельный каталог данных, добавьте окружение:

```json
{
  "mcpServers": {
    "vk": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/vk-ai-cli-mcp",
        "run",
        "vk-ai",
        "mcp",
        "serve"
      ],
      "env": {
        "VK_AI_DATA_DIR": "/secure/test/vk-ai-data",
        "VK_AI_PROXY_URL": "socks5h://proxy.example:1080",
        "VK_AI_PROXY_USERNAME": "proxy-login",
        "VK_AI_PROXY_PASSWORD": "proxy-password"
      }
    }
  }
}
```

Доступные по умолчанию read-only tools:

- `vk_profiles_list`
- `vk_auth_status`
- `vk_session_ensure`
- `vk_account_whoami`
- `vk_audio_list`
- `vk_audio_search`
- `vk_audio_get`
- `vk_audio_from_post`
- `vk_audio_popular`
- `vk_messages_list`
- `vk_messages_history`
- `vk_wall_list`
- `vk_reactions_get`
- `vk_friends_requests`
- `vk_groups_get`

`vk_session_ensure` продлевает сессию молча и не падает, когда её продлить нельзя: он возвращает
`stage` (`live`, `renewed`, `challenge_required`, `login_required`, `unavailable`) и, для проверки,
`challenge_url`. Клиент может показать ссылку и повторить вызов после подтверждения. В отличие от
остальных инструментов по умолчанию, он не помечен read-only: он переписывает локальное состояние
сессии.

Write tools по умолчанию вообще отсутствуют в `tools/list`. Для их регистрации сервер должен быть
явно запущен так:

```console
uv run vk-ai mcp serve --allow-write
```

После этого доступны:

- `vk_messages_send`
- `vk_wall_post`
- `vk_wall_delete`
- `vk_reactions_set`
- `vk_friends_respond`
- `vk_groups_membership_set`

Каждый write tool сначала вызывайте с `confirm=false`: он вернёт preview и не обратится к VK.
Сервер не хранит состояние между вызовами и не требует, чтобы preview был сделан: вызов с
`confirm=true` выполняет действие сразу. Поэтому показывайте пользователю preview и вызывайте
`confirm=true` только после его явного согласия.

Ошибки инструментов возвращаются модели с типом и безопасным текстом, например
`ProfileNotFoundError: Profile 'x' does not exist.` или `OutcomeUnknownError: …` — во втором
случае запрос мог дойти до VK, и повторять write вслепую нельзя.

MCP не принимает пароль, cookies или token, не выполняет login/logout и не предоставляет raw HTTP.

## Чек-лист для тестировщика

Последовательность smoke-теста:

1. `uv sync --frozen`
2. `uv run vk-ai doctor`
3. `uv run vk-ai profile create test`
4. `uv run vk-ai auth login test`
5. `uv run vk-ai auth status test --json`
6. `uv run vk-ai account whoami test --json`
7. `uv run vk-ai audio list test --limit 5 --json`
8. `uv run vk-ai audio search test "известный трек" --limit 5 --json`
9. При наличии поста с аудио — `audio post`.
10. Проверить `messages list`, `wall list`, `friends requests` и `groups get` на безопасных целях.
11. При наличии MCP-клиента — проверить read-only список tools и вызвать `vk_auth_status`.
12. Для отдельного write-smoke запустить MCP с `--allow-write`, получить preview с `confirm=false`,
    затем выполнить ровно одно заранее согласованное действие с `confirm=true`.
13. В конце — `uv run vk-ai auth clear test` и повторно проверить `auth status`.

Для проверки нескольких аккаунтов создайте разные профили. Не используйте один профиль для двух
аккаунтов одновременно.

## Возможные ошибки

Ошибки синтаксиса и аргументов CLI завершаются с кодом `2`, а безопасные ошибки выполнения — с
кодом `1`. В обоих случаях CLI печатает короткое сообщение без Python traceback и локальных путей.
Непредвиденная ошибка тоже даёт код `1` и только имя типа исключения; полный traceback для
отладки покажет `VK_AI_DEBUG=1`. Отказ на вопрос подтверждения write-команды завершает её
с кодом `1` без вывода preview.

### `logged_out`

Cookies отсутствуют или сессия истекла. Повторите:

```console
uv run vk-ai auth login personal
```

Либо импортируйте действующую сессию из локального браузера:

```console
uv run vk-ai auth import-cookies personal --file /secure/path/vk-cookies.json --replace
```

### `VK rate-limited the login` или `Flood Control`

В `--method auto` программа не повторяет password POST и вместо этого предложит QR. Если VK
отклонил и QR-вход, не повторяйте его сразу: подождите и запустите одну новую попытку позднее.
Программа не перебирает proxy и не выполняет автоматические повторы POST. Код VK
`password_bruteforce` также попадает в эту категорию; выдержите указанный VK cooldown (он может
составлять несколько часов).

### Ошибка конфигурации proxy

Проверьте, что `VK_AI_PROXY_URL` содержит схему, host и port, например
`socks5h://proxy.example:1080`. Если задана одна credential-переменная, необходимо задать и вторую.
После изменения окружения перезапустите CLI или MCP-процесс. Значения credentials в баг-репорт не
включайте.

### `VK requires an additional interactive verification`

VK запросил проверку, которую текущий HTTP-flow не смог завершить автоматически. Если CLI показал
`Complete this VK challenge`, откройте ссылку, завершите проверку и вставьте финальный URL из
адресной строки. Если финального URL нет, вставьте показанный страницей `success_token`. Не
передавайте разработчику cookies, исходный challenge URL или токен.

### `The profile is busy in another process`

Для этого профиля уже выполняется login или другая операция. Дождитесь завершения первого процесса.

### `VK audio could not be read`

Возможные причины: сессия истекла, раздел скрыт настройками приватности либо VK изменил private audio
endpoint. Сначала проверьте `auth status` и `account whoami`.

### Команда отсутствует после обновления

Обновите окружение:

```console
git pull --ff-only
uv sync --frozen
uv run vk-ai --version
```

## Как оформить безопасный баг-репорт

Приложите:

- ОС и её версию;
- вывод `uv --version`;
- вывод `uv run python --version`;
- вывод `uv run vk-ai --version`;
- вывод `uv run vk-ai doctor --json`;
- точную команду без телефона/email;
- ожидаемый и фактический результат;
- безопасный текст ошибки и последовательность шагов;
- использовались ли OTP, captcha и новый или уже существующий профиль — без самих кодов.

Не прикладывайте:

- пароль;
- телефон или email, если это не требуется отдельно;
- OTP-код или captcha answer;
- `cookies.json` или содержимое cookies;
- `remixsid`, token и полные HTTP headers;
- несокращённые сетевые дампы, HAR-файлы или скриншоты с личными данными.

## Как работает вход без браузера

В режиме `auto` доступны два независимых HTTP-flow. Первый использует поддерживаемую линию
[`vk_api`](https://github.com/python273/vk_api) для VK ID password-login, OTP и cookie jar.
Встроенный в `vk_api 11.10.1` адрес старой формы больше не отдаёт `window.init`, поэтому HTTP-сессия
направляет только этот bootstrap на текущую first-party форму мобильного сайта VK ID. Класс
`CookieOnlyVkApi` переопределяет `_api_login` пустой реализацией, поэтому стадия получения токена
Desktop app не запускается.

Второй flow создаёт QR challenge через `auth.getAuthCode`, опрашивает `auth.checkAuthCode`, при
необходимости подтверждает OTP через `auth.validateAuthCode` и завершает first-party
`connect_code_auth`, после чего сохраняет только web cookies. Реализация основана на совместимом
порядке запросов из открытых VK-клиентов, но не использует их код. Собственное приложение в VK
Developers ни для одного из этих режимов не создаётся.

Все login- и action-запросы идут через одну cookie-сессию
[`curl_cffi`](https://github.com/lexiforest/curl_cffi) с фиксированным Chrome-профилем TLS/JA3 и
HTTP/2. Отдельный процесс браузера не запускается. Профиль не меняется между запросами, POST/write
не повторяются автоматически, proxy и внешние captcha-сервисы не используются. Это делает сетевой
слой похожим на обычный Chrome, но не гарантирует вход: при risk-based проверке команда покажет
challenge для ручного прохождения владельцем аккаунта.

ID активного аккаунта определяется через cookie-authenticated `feed2.php`. Аудио использует текущий
web-адаптер `vk_api.audio` для `m.vk.ru/audio` и `al_audio.php`; его обычно token-backed bootstrap
`users.get` заменён уже определённым owner ID. Официальные методы VK API не вызываются.

При несовместимом изменении VK операция должна завершиться безопасной ошибкой, а не переключиться на
token scraping, случайную ротацию fingerprint/proxy или произвольный endpoint.

## Разработка

```console
uv sync --frozen
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
uv build
```

Unit-тесты не обращаются к VK. Live smoke-тест выполняется отдельно на аккаунте, принадлежащем
тестировщику.

Уязвимости и случайное раскрытие учётных данных следует отправлять только по инструкции из
[`SECURITY.md`](SECURITY.md), а не в публичный issue.

Дизайн и план реализации:

- [`docs/superpowers/specs/2026-08-26-vk-cookie-session-automation-design.md`](docs/superpowers/specs/2026-08-26-vk-cookie-session-automation-design.md)
- [`docs/superpowers/plans/2026-08-26-vk-cookie-session-automation.md`](docs/superpowers/plans/2026-08-26-vk-cookie-session-automation.md)

## Лицензия

[MIT](LICENSE)
