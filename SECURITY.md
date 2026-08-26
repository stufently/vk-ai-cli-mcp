# Security policy

## Supported version

This project is pre-alpha. Only the current `main` branch is supported with security fixes.

## Reporting a vulnerability

Do not open a public issue for vulnerabilities, leaked credentials, authentication bypasses, or
cookie exposure. Use a private
[GitHub Security Advisory](https://github.com/stufently/vk-ai-cli-mcp/security/advisories/new).

Never include a real password, OTP code, captcha answer, `cookies.json`, `remixsid`, access token,
raw HTTP headers, HAR file, or an unredacted screenshot. A reproducer should use synthetic values and
an account owned by the reporter.

## If credentials were exposed

1. Terminate the affected VK sessions in VK's security settings.
2. Change the account password if it was exposed.
3. Remove the local session with `uv run vk-ai auth clear PROFILE`.
4. Delete the public message, artifact, log, or issue containing the secret.
5. Report the incident privately with no copy of the credential itself.

Local session cookies are bearer credentials. The application stores them outside the repository;
on Unix, profile directories use mode `0700` and JSON files use mode `0600`. Passwords, OTP codes,
and captcha answers must never be persisted.
