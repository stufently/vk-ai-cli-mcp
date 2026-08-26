# vk-ai-cli-mcp

An early, cookie-first foundation for automating **your own** VK account. It logs in through VK's
normal web authentication over HTTP, stores the resulting cookie session, and deliberately skips
the OAuth/token stage associated with an application in VK Developers. A real browser and
Playwright are not required for the supported login flow.

This project is pre-alpha. It currently provides profile and session management plus an internal,
same-origin HTTP bridge. Account actions and MCP tools will be added as explicit typed adapters;
there is intentionally no arbitrary endpoint tool.

## Important warning

This is unofficial web automation. VK can change its login flow or private endpoints at any time,
require additional verification, rate-limit requests, or restrict an account. Use a dedicated test
account first. The project does not rotate proxies, evade challenges, solve captchas, scrape OAuth
tokens, send bulk messages, or automate accounts you do not own.

Session cookies are bearer credentials. The CLI stores them outside the repository under the OS
application-data directory with file mode `0600`. Passwords, OTP codes and captcha answers are
never saved.

## Install and run

Python 3.12 or newer and [uv](https://docs.astral.sh/uv/) are recommended:

```console
uv sync
uv run vk-ai profile create personal --login "+79990000000"
uv run vk-ai auth login personal
uv run vk-ai auth status personal
```

The password is accepted only through a hidden terminal prompt. OTP and captcha prompts appear only
when VK asks for them. One command performs at most one login attempt and does not retry flood-control
errors.

Useful commands:

```console
uv run vk-ai profile list
uv run vk-ai profile show personal
uv run vk-ai auth clear personal
uv run vk-ai doctor
```

Set `VK_AI_DATA_DIR` to override the application-data location, for example in an isolated test:

```console
VK_AI_DATA_DIR=/secure/path uv run vk-ai profile create test
```

`auth clear` removes only the locally stored cookies. It does not terminate other VK sessions on
the server.

## How browserless login works

The project pins the maintained [`vk_api`](https://github.com/python273/vk_api) compatibility line
and reuses its VK ID web-login, OTP and cookie handling. `CookieOnlyVkApi` overrides `_api_login`
with a no-op, so the Desktop-app token stage is never performed. A regression test protects this
boundary.

Private library calls are isolated in one module. If VK or `vk_api` changes this flow, login fails
closed with a sanitized error; it does not fall back to token scraping or browser fingerprint
spoofing.

## Development

```console
uv sync
uv run ruff check .
uv run mypy
uv run pytest
uv build
```

Tests do not contact VK. A live smoke test must use an account owned by the operator and should be
run manually only after the unit suite passes.

The current Russian design and implementation plan are in
[`docs/superpowers/specs/2026-08-26-vk-cookie-session-automation-design.md`](docs/superpowers/specs/2026-08-26-vk-cookie-session-automation-design.md)
and
[`docs/superpowers/plans/2026-08-26-vk-cookie-session-automation.md`](docs/superpowers/plans/2026-08-26-vk-cookie-session-automation.md).
