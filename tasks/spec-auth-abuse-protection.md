# Spec: API key abuse protection

## Objective

Protect Clerk verification from repeated invalid-key requests and prevent a
production deployment from serving protected routes without Clerk configuration
or rate limiting. Preserve the current authentication error envelope and quota.

## Contract

- A supplied API key is rate-limited before Clerk verifies it when Redis is
  available; requests without a key still return 401 without consuming a quota.
- A rate-limit rejection returns 429 before calling Clerk.
- Redis failure remains fail-open outside production and becomes
  `503 SERVICE_UNAVAILABLE` in production.
- `/health/ready` continues to require both PostgreSQL and Redis.
- `CLERK_SECRET_KEY` is required and non-empty in production settings. It remains
  optional in development and test, where protected requests still fail closed.
- Quota remains 100 requests per key per 60-second fixed window. API keys are
  hashed before being used in Redis and are never logged.

## Commands

```bash
uv run pytest tests/test_auth.py tests/test_rate_limit.py tests/test_items_api.py tests/test_config.py tests/test_lifespan.py
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

## Project Structure

- `app/auth/rate_limit.py`: limiter behavior and unavailable error.
- `app/items/router.py`: rate limit before protected-scope verification.
- `app/core/config.py` and `app/main.py`: production Clerk requirement and
  environment-specific limiter policy.
- `tests/`: configuration, limiter, auth-order, and lifespan behavior.

## Code Style

Keep HTTP status mapping in the dependency and keep Redis failure policy in the
limiter. Reuse `AppError` and the existing error response envelope.

## Testing Strategy

Use deterministic Redis fakes and HTTPX `ASGITransport`; do not call Clerk,
PostgreSQL, or Redis. Verify both allowed and rejected requests, unavailable Redis
in production and non-production, and configuration validation.

## Boundaries

- Always: authenticate every protected request; hash API keys; return generic
  infrastructure errors.
- Ask first: change quota values, keying strategy, readiness dependencies, or
  non-production failure policy.
- Never: log or persist a presented key, or accept a key when Clerk is unavailable.

## Success Criteria

- A present invalid key reaches the limiter before Clerk; a rejected request does
  not call Clerk.
- A missing key remains 401 and does not consume quota.
- Production Redis rate-limit failure returns 503; non-production remains
  fail-open.
- Production settings reject absent or empty Clerk secrets; test/development
  settings still permit them.
- Existing quota headers and error envelopes remain intact.

## Open Questions

None. Production fail-closed behavior was approved by the user.
