# vk-ai-cli-mcp

An early, cookie-first foundation for automating **your own** VK account. It logs in through VK's
normal web authentication over HTTP, stores the resulting cookie session, and deliberately skips
the OAuth/token stage associated with an application in VK Developers. A real browser and
Playwright are not required for the supported login flow.

This project is pre-alpha. It currently provides profile and session management, authenticated
account identity, read-only audio actions and a read-only MCP server. There is intentionally no
arbitrary endpoint tool.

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
uv run vk-ai account whoami personal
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

Read audio metadata visible to the authenticated account:

```console
uv run vk-ai audio list personal --limit 20
uv run vk-ai audio search personal "artist or track" --limit 20
uv run vk-ai audio albums personal
uv run vk-ai audio track personal OWNER_ID AUDIO_ID
uv run vk-ai audio post personal POST_OWNER_ID POST_ID
uv run vk-ai audio popular personal
```

Stream URLs are omitted by default. The local CLI can include them only after the explicit
`--include-url` flag; the MCP server never exposes them. Audio support reuses the maintained
`vk_api.audio` web adapter for `m.vk.ru/audio` and `al_audio.php`. Its normally token-backed
`users.get` bootstrap is replaced with the authenticated owner ID returned by `feed2.php`, so no
official VK API method is called.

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

Private library calls are isolated in small compatibility modules. If VK or `vk_api` changes these
flows, the operation fails closed with a sanitized error; it does not fall back to token scraping
or browser fingerprint spoofing.

## MCP server

Authenticate locally first, then start the stdio server:

```console
uv run vk-ai mcp serve
```

Example client configuration when this repository is at `/absolute/path/vk-ai-cli-mcp`:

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

Available tools:

- `vk_profiles_list`
- `vk_auth_status`
- `vk_account_whoami`
- `vk_audio_list`
- `vk_audio_search`
- `vk_audio_get`
- `vk_audio_from_post`
- `vk_audio_popular`

All tools are read-only. Login, cookie clearing, stream URLs, raw HTML and arbitrary HTTP requests
are deliberately absent from MCP.

## Current boundaries

Messages, wall writes, likes, friend requests and group changes are not implemented yet. Their
private web contracts contain per-page hashes and change frequently; implementing them without a
sanitized capture from an owned test account would be guesswork. The current code fails closed
instead of shipping old `al_im.php` or `al_wall.php` payloads copied from legacy scripts.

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
