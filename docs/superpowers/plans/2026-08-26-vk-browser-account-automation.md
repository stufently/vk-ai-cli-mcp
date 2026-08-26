# VK browser account automation — implementation plan

> **SUPERSEDED:** browser-first runtime заменён cookie-first HTTP runtime. Реализацию вести по
> [`2026-08-26-vk-cookie-session-automation.md`](2026-08-26-vk-cookie-session-automation.md).

**Goal:** построить CLI и MCP-сервер, которые работают с пользовательским аккаунтом VK через
отдельный persistent browser profile и web UI, без обязательного VK Developers app или user token.

**Spec:**
[`../specs/2026-08-26-vk-browser-account-automation-design.md`](../specs/2026-08-26-vk-browser-account-automation-design.md)

## Global constraints

- Python `>=3.12`, async Playwright, strict typing.
- Основной backend — Playwright persistent context; HTTP/private API backend не добавлять.
- Login/password/OTP/captcha вводит только пользователь в headed browser.
- Не экспортировать cookies, local storage, HTML, Page/Locator или raw browser tools через CLI/MCP.
- Не добавлять stealth, fingerprint spoofing, proxy rotation, captcha solvers или mass actions.
- Один browser profile обслуживает не более одной операции одновременно.
- Каждый write action имеет precondition, target verification и postcondition.
- После ambiguous timeout write action возвращает `outcome_unknown`, а не повторяет submit.
- CI не открывает реальный VK и не содержит authenticated state.
- `services/` не импортирует Typer, Rich, MCP или Playwright locators.
- MCP read-only по умолчанию; write требует server opt-in и `confirm=true`.
- Все профили и diagnostics находятся в platform app data, не в repository checkout.
- Код, docstrings, README, CLI messages и commit subjects — английские.
- Ruff, mypy strict, pytest и package build должны проходить перед release.
- Каждый task коммитится отдельно; stage только файлы текущего task.

## Target structure

```text
src/vk_ai/
├── __init__.py
├── __main__.py
├── cli.py
├── config.py
├── constants.py
├── context.py
├── exceptions.py
├── logging.py
├── output.py
├── redaction.py
├── models/
├── browser/
│   ├── runtime.py
│   ├── session.py
│   ├── profiles.py
│   ├── locks.py
│   ├── state.py
│   ├── diagnostics.py
│   ├── selectors.py
│   ├── pages/
│   └── actions/
├── services/
├── commands/
└── mcp_server/
tests/
├── fixtures/vk_web/
├── unit/
├── browser/
├── cli/
├── mcp/
└── live/
```

## Task 1: Scaffold browser-first package

**Deliverables**

- Create `pyproject.toml`, `.python-version`, `.gitignore`, `LICENSE`, package skeleton and test
  directories.
- Dependencies: `playwright>=1.62,<2`, Typer, Rich, Pydantic v2, platformdirs, filelock and MCP v2.
- Dev dependencies: pytest, pytest-asyncio, pytest-cov, ruff, mypy and build.
- Add console scripts `vk-ai` and `vk-ai-cli-mcp`.
- Ignore `.auth/`, `browser-data/`, diagnostics, traces, screenshots and Playwright artifacts even
  though runtime must never create them in the repository.
- Add a release-version smoke test.

**Verify**

```bash
uv sync --dev
uv run pytest tests/unit/test_version.py -v
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv build
```

**Commit:** `Scaffold browser automation package`

## Task 2: Configuration, public errors and redaction

**Deliverables**

- Implement immutable `Settings`, `BrowserSettings`, `LimitSettings` and `MCPSettings`.
- Precedence: CLI > allowed `VK_AI_*` env > TOML > defaults.
- Reject auth/session data keys such as cookie, token, login, password and storage state in config
  and environment.
- Implement public exception hierarchy and exit codes from spec section 16.
- Implement recursive `redact()` for cookie names, headers, VK session values, login form fields,
  phone/email patterns and filesystem paths under profile storage.
- Logging always targets stderr and never logs message/post bodies by default.

**Tests**

- precedence and invalid value tests;
- secret-key rejection tests;
- nested redaction and URL-query redaction;
- exception serialization and exit codes;
- ensure stdout remains empty during logging tests.

**Commit:** `Add configuration and safe errors`

## Task 3: Named profiles and exclusive locks

**Deliverables**

- Implement slug validation and platform-specific app data root.
- Create `ProfileMetadata` with schema version, slug, browser choice, expected VK identity and
  timestamps. Do not put cookies or credentials in metadata.
- Create profile directories with restrictive POSIX modes.
- Implement create/list/show/remove profile operations.
- Implement an interprocess profile lock held for the full browser context lifetime.
- Store PID and start timestamp for diagnostics; only clear a stale lock after validating PID.
- Profile removal requires a separate confirmed service method and refuses an active lock.

**Tests**

- path traversal and invalid slug rejection;
- permissions on POSIX;
- two-process lock contention;
- stale and live lock behavior;
- active profile removal refusal;
- metadata migration from an older schema fixture.

**Commit:** `Add browser profile management`

## Task 4: Browser runtime, installer and doctor checks

**Deliverables**

- Wrap `async_playwright()` lifecycle behind a small protocol.
- Implement bundled Chromium and explicit Chrome/Chromium channel/executable selection.
- Implement `vk-ai browser install` using the current Python interpreter and
  `python -m playwright install chromium` without a shell.
- Implement temporary-context launch probe.
- Implement doctor checks for browser binary, display, app-data permissions, profile lock and VK
  reachability.
- Never install Linux packages with sudo/root; print a manual remediation command.
- Fail if configured user data directory points at a known default everyday Chrome profile.

**Tests**

- fake subprocess tests for installer command and exit propagation;
- fake runtime tests for installed/missing/broken browser;
- display and filesystem doctor checks;
- guard against main Chrome profile paths.

**Commit:** `Add browser runtime diagnostics`

## Task 5: Persistent session lifecycle

**Deliverables**

- Implement `BrowserSession` as an async context manager.
- Acquire profile lock before Playwright launch and release it after context close.
- Call `launch_persistent_context()` with the dedicated `browser-data/` directory.
- Use stable configured locale, timezone and viewport; do not randomize user-agent.
- Close extra blank pages and expose one controlled working page to page objects.
- Guarantee context close on cancellation and exceptions.
- Support headed default and explicit headless mode; login always forces headed.

**Tests**

- fake Playwright lifecycle and cancellation cleanup;
- lock ordering;
- persistent directory selection;
- headed login override;
- no stealth/custom user-agent launch arguments;
- no concurrent context for the same profile.

**Commit:** `Implement persistent browser sessions`

## Task 6: Auth state detection and interactive login

**Deliverables**

- Add a sanitized local fixture for logged-out, logged-in, challenge and blocked pages in Russian
  and English.
- Implement semantic login and identity page objects.
- Return typed states: authenticated, logged out, challenge required, account blocked and unknown.
- Implement `SessionService.login`, `status`, `open` and `logout`.
- Login opens `https://vk.com/`, waits for manual completion and never fills auth fields.
- On first successful login, return detected identity for explicit binding to profile metadata.
- On later runs, identity mismatch blocks every write action.
- `logout` uses visible VK logout UI; profile deletion is a distinct operation.

**Tests**

- all state fixtures in `ru` and `en`;
- login never calls `fill`, reads input values or enables tracing;
- identity binding and mismatch;
- timeout becomes `human_action_required`;
- logout postcondition is logged-out state.

**Manual smoke**

- create a dedicated test profile;
- complete login/2FA manually;
- close and reopen to verify persistence;
- provoke no write actions.

**Commit:** `Add interactive browser login`

## Task 7: Locator registry and atomic action framework

**Deliverables**

- Implement named `LocatorSpec` with role, test-id, localized text and versioned CSS fallbacks.
- Record which fallback matched without recording visible personal text.
- Implement `BrowserAction` protocol and `ActionRunner`.
- Runner enforces auth, identity, rate limit, access policy, precondition and postcondition.
- Implement read retry only before a mutation starts.
- Implement write outcome states `succeeded`, `failed_before_submit` and `outcome_unknown`.
- Add per-profile in-process idempotency cache for explicit idempotency keys.

**Tests**

- locator priority and localization;
- generated-class/XPath linter test for selector registry;
- no retry after submit;
- postcondition recovery after navigation timeout;
- identity and policy checks happen before page mutation;
- bounded result sizes.

**Commit:** `Add atomic browser action framework`

## Task 8: Diagnostics with privacy controls

**Deliverables**

- Implement sanitized audit events and diagnostic IDs.
- Diagnostics are disabled by default and stored outside the repo with restrictive permissions.
- `trace-on-error` must refuse login/VK ID pages.
- Screenshot capture masks password/OTP inputs and known message composers.
- Add TTL metadata and `diagnostics list|purge` services.
- Never capture HAR in v0.1.

**Tests**

- no artifact without opt-in;
- login-page refusal;
- masking hooks called before screenshot;
- TTL purge targets only the diagnostics root;
- logs omit bodies, cookies and profile-data absolute paths.

**Commit:** `Add privacy-safe browser diagnostics`

## Task 9: Read vertical slice

**Deliverables**

- Add sanitized fixtures and page objects for user profile, feed, message list/history, wall,
  friend requests and group summary.
- Implement typed read actions and result models:
  `GetUser`, `ListFeed`, `ListConversations`, `GetMessageHistory`, `ListWall`,
  `GetReactionState`, `ListFriendRequests`, `GetGroup`.
- Parse only visible data required by public models.
- Handle virtualized lists with bounded scrolling and `max_items`.
- Normalize VK URLs and IDs; reject external domains and ambiguous targets.

**Tests**

- Russian and English fixtures;
- empty/loading/private/deleted targets;
- virtualized list termination and deduplication;
- output never contains hidden DOM, cookies or arbitrary attributes;
- result size hard limits.

**Manual smoke**

- read only on a dedicated test account;
- compare parsed identity and counts with visible UI;
- record no personal fixture data.

**Commit:** `Add browser read actions`

## Task 10: Messaging write slice

**Deliverables**

- Implement `SendMessage` only for one explicitly selected existing conversation.
- Target preview includes normalized peer identity and conversation title before confirmation.
- Verify composer target immediately before input.
- Postcondition matches the sent marker/message in the selected conversation.
- Use caller-provided idempotency key to prevent accidental duplicate sends in one process.
- Do not implement recipient discovery plus send, bulk lists, forwarding loops or auto-replies.

**Tests**

- wrong-conversation guard;
- confirm=false preview has no mutation;
- successful send postcondition;
- timeout before submit vs after submit;
- duplicate idempotency key;
- message body absent from logs and diagnostics metadata.

**Manual smoke**

- send a unique marker to a test conversation owned by the developer;
- verify marker once;
- manually remove it if VK UI supports removal.

**Commit:** `Add guarded message sending`

## Task 11: Wall and reaction write slice

**Deliverables**

- Implement create text post on the authenticated user's own wall.
- Implement delete only for an own post after ownership verification.
- Implement like/unlike for one explicit wall object with current-state precondition.
- All actions provide preview, require confirmation at service/MCP boundary and verify final state.
- No repost, comments, attachments or scheduled post in this task.

**Tests**

- ownership and wrong-target guards;
- already-liked/unliked idempotent result;
- create/delete postconditions;
- ambiguous submit outcome;
- no duplicate post after timeout.

**Commit:** `Add wall and reaction actions`

## Task 12: Friend and group membership write slice

**Deliverables**

- Implement accept/decline for one explicit incoming friend request.
- Implement join/leave for one explicit group.
- Re-read target name/ID and current state immediately before mutation.
- Refuse bulk lists, recommendations, invites and private group workflows requiring extra text.
- Return previous state, final state and normalized target.

**Tests**

- stale request and changed target;
- already-member/not-member idempotency;
- private/blocked/unavailable group;
- confirmation preview;
- postcondition and outcome unknown paths.

**Commit:** `Add social relationship actions`

## Task 13: Service layer and rate policy

**Deliverables**

- Define action protocols so services can be tested without Playwright.
- Implement session, user, feed, message, wall, reaction, friend and group services.
- Add per-profile read/write token buckets and minimum write interval.
- No code tries to discover or maximize VK limits.
- Validate that one service call maps to one bounded target/action.
- Keep all result models stable and JSON serializable.

**Tests**

- fake action backend for every service;
- rate-limit boundary and clock injection;
- write policy and confirmation;
- services import no Playwright/Typer/Rich/MCP modules;
- stable JSON schemas.

**Commit:** `Build browser action services`

## Task 14: CLI adapters

**Deliverables**

- Build command tree from spec section 13.
- Root callback builds `AppContext`; commands call services only.
- Implement table/json/jsonl output with stdout purity.
- Interactive destructive confirmations go to stderr/TTY.
- Non-interactive write requires `--yes`; otherwise fail closed.
- `auth login` displays the VK automation terms warning before first use.
- `browser open` allows manual continuation but exposes no automation primitives.

**Tests**

- command help and exit codes;
- fake-service happy/error paths;
- JSON stdout contains only JSON;
- no login/password/token/cookie options;
- write confirmation and non-TTY refusal;
- terms warning acknowledgement metadata contains no identity.

**Commit:** `Add browser automation CLI`

## Task 15: MCP server and tools

**Deliverables**

- Build MCP v2 server over service interfaces.
- Register read tools by default and write tools only when `allow_write` is enabled.
- Write tools require `confirm=true`; `confirm=false` returns a preview.
- Add read/write/open-world annotations, but enforce policy in services.
- Return structured Pydantic results and `ToolError` mappings.
- stdio logs only to stderr; HTTP binds loopback by default with transport security.
- Do not register generic browser, arbitrary URL, selector, click, fill, eval, HTML or cookie tools.

**Tests**

- real MCP client against in-process fake services;
- default tool list contains no write tools;
- allow-write plus confirm enforcement;
- schema snapshots;
- stdout transport purity;
- explicit deny-list assertion for generic primitives.

**Commit:** `Add guarded VK browser MCP tools`

## Task 16: End-to-end fixture workflows

**Deliverables**

- Run CLI and MCP adapters through real services/actions/page objects against a local fixture site.
- Cover login-state detection, read list, confirmed message send, wall post/delete and relationship
  state changes.
- Simulate delayed navigation, redesigned selector fallback, challenge interruption and browser crash.
- Assert context and lock cleanup after SIGINT/cancellation.

**Verify**

```bash
uv run pytest tests/browser tests/cli tests/mcp -v
uv run pytest --cov=vk_ai --cov-report=term-missing
```

**Commit:** `Add browser workflow integration tests`

## Task 17: Manual live validation

This task is opt-in and must use a dedicated account controlled by the developer.

**Checklist**

- Browser profile survives restart.
- Identity matches metadata.
- Challenge causes human handoff.
- Read actions match visible UI.
- Each enabled write vertical slice creates at most one explicit change.
- Test-created wall content is removed through the supported guarded action.
- No profile data, screenshots or traces appear in repository files or git status.
- Re-run with network interruption after submit and verify no automatic duplicate.

Live credentials/session state are never committed, copied into issues or uploaded as CI artifacts.

**Commit:** none unless the validation reveals a code/test/documentation change.

## Task 18: Documentation, CI and release

**Deliverables**

- README quick start: install, browser install, profile create, manual login, status and MCP setup.
- Prominent limitations: VK permission requirement, ban risk, UI maintenance and no guarantee of
  full action coverage.
- Security document: profile directory is bearer access; backup and filesystem guidance.
- Troubleshooting for missing browser, display, lock, logged-out, challenge, identity mismatch and UI
  change.
- Architecture/action-authoring guide requiring fixture, precondition and postcondition.
- CI for Python 3.12/3.13/3.14 without browser network access to VK.
- Package build and wheel smoke test in a clean virtual environment.
- Release workflow with trusted publishing and no browser/profile artifacts.

**Verify**

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=vk_ai --cov-report=term-missing
uv build
git status --short
```

**Commit:** `Document and package browser release`

## Final review gates

- Search repository for obsolete primary-path terms:

```bash
rg -n 'client_id|client_secret|password grant|access[_ -]?token|oauth\.vk|api\.vk' \
  src tests README.md docs --glob '!docs/superpowers/specs/2026-08-26-vk-ai-cli-mcp-design.md' \
  --glob '!docs/superpowers/plans/2026-08-26-vk-ai-cli-mcp.md'
```

Every match outside historical documents must be an explicit prohibition, migration note or optional
future official backend reference.

- Search for dangerous generic browser surface:

```bash
rg -n 'page\.evaluate|add_init_script|arbitrary.*(click|fill|url)|storage_state|cookies\(' src
```

Each match requires review; MCP/CLI adapters must contain none.

- Verify profile/diagnostic paths resolve outside repository.
- Verify fixtures contain no real personal data or VK session markers.
- Verify every write action has named precondition and postcondition tests.
- Verify a clean install documents the separate browser binary step.
- Verify current spec is the only document marked ready for implementation.
