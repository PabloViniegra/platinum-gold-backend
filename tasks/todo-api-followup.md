# Tasks: API follow-up hardening

- [x] Rate-limit supplied keys before Clerk; keep missing-key requests uncounted.
- [x] Fail closed on rate-limit Redis errors in production; retain non-production fail-open.
- [x] Require a non-empty Clerk secret in production settings.
- [x] Add private ETag/304 support for item-by-id GET and document it.
- [x] Run focused tests, full pytest, Ruff, formatting, and Pyright.
