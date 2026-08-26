# VK cookie-session automation — implementation plan

**Status:** Tasks 1–6 are implemented. The second offline-safe slice adds account identity,
read-only audio adapters and a read-only MCP server. Live VK login and mutable account actions remain
explicit follow-ups because CI and repository fixtures contain no account credentials.

**Spec:**
[`../specs/2026-08-26-vk-cookie-session-automation-design.md`](../specs/2026-08-26-vk-cookie-session-automation-design.md)

## Constraints

- `vk_api>=11.10.1,<12` is the compatibility dependency.
- Never call the `vk_api` token/OAuth stage.
- Never persist password, OTP or captcha answer.
- Tests never access VK.
- Private library use is isolated in one module and covered by regression tests.
- One login attempt per explicit CLI invocation; no retry on auth/flood errors.

## Task 1: Scaffold

Create packaging, constants, errors, redaction, settings and version tests. Support Python 3.12–3.14
with Typer, Rich, Pydantic, platformdirs, filelock and `vk_api`.

Verify: `ruff`, `mypy --strict`, `pytest`, `uv build`.

## Task 2: Profiles and cookie store

Implement named profiles, secure JSON files, path validation and interprocess locks. The cookie store
implements the small `jconfig` interface expected by `vk_api` but persists only cookie data.

Verify permissions, traversal rejection, lock contention and no secret representation.

## Task 3: Cookie-only auth adapter

Subclass/wrap `VkApi`, override token stage with a no-op, inject secure storage and callbacks, map
library exceptions to public errors and implement login/status/clear.

Regression test that OAuth/token endpoints are never touched and no automatic login retry occurs.

## Task 4: CLI and doctor

Add profile and auth commands, TTY secret prompts, first-use warning, JSON/table output and dependency
doctor checks. No secret argv options.

## Task 5: Same-origin HTTP bridge

Build internal authenticated requests client from stored cookies, enforce host allowlist and redirect
checks, and implement parsers for common VK `<!>`/`al` response envelopes.

Do not expose raw requests in CLI/MCP.

## Task 6: Documentation and release checks

Document setup, risks, troubleshooting, cookie storage and live smoke procedure. Run all quality
checks, build wheel, inspect repository for secrets, then commit and push task-scoped changes.

## Follow-up typed actions

Implemented without live credentials:

- current-account ID via the cookie-authenticated `feed2.php` response;
- audio list/search/albums/track/post/popular via `vk_api.audio`, with its `users.get` bootstrap
  replaced locally;
- read-only MCP tools for profiles, session status, account ID and audio metadata.

Still requires sanitized live contracts, implemented one at a time: message list/send, own wall
post/delete, like state, friend requests and group membership. Each write action requires explicit
target, confirmation and postcondition.
