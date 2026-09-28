# Implementation Plan: API follow-up hardening

## Overview

Implement the two capabilities in `tasks/capability-map-api-followup.md` using
existing FastAPI dependencies and HTTP tests. No schema, dependency, or database
migration changes are needed.

## Architecture Decisions

- Order the existing router-level dependencies so a supplied key is limited
  before Clerk verification; a missing key is not counted.
- Keep Redis rate-limit failure fail-open in development/test and fail-closed in
  production, while readiness continues to require Redis.
- Validate the production Clerk secret in `Settings`, not during each request.
- Use a weak content-derived ETag for GET revalidation and `private, no-cache`;
  do not enable public caching.

## Task List

1. [x] `auth-abuse-protection`: add regression tests, implement limiter ordering,
   environment-specific Redis failure behavior, and production Clerk validation.
2. [x] `conditional-item-response`: add regression tests, implement ETag/304 behavior,
   update OpenAPI and README.

## Verification Checkpoints

- [x] After task 1: auth, limiter, config, and lifespan tests pass.
- [x] After task 2: item HTTP tests pass, including 304 headers and OpenAPI.
- [x] Final: full pytest, Ruff check/format, and Pyright pass.

Verification: `uv run pytest` (293 passed, 7 deselected), `uv run ruff check .`,
`uv run ruff format --check .`, and `uv run pyright` all pass.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Limiting before authentication changes dependency order | Incorrect auth or quota behavior | HTTP regression tests cover missing, rejected, and valid keys |
| Redis outage blocks production reads | Availability reduction | Explicit 503, health readiness already marks Redis down, fail-open retained outside production |
| ETag does not match serialized representation | Incorrect 304 | Use weak validator and test returned representation across requests |
| Shared cache serves authenticated content | Data exposure | Send `Cache-Control: private, no-cache`; never send `public` |
