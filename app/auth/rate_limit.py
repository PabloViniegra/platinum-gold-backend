import hashlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Protocol, cast

from fastapi import Depends, Request, Response, Security
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.dependencies import api_key_header
from app.core.database import DATABASE_CONNECTION_ERRORS
from app.core.exceptions import AppError

RATE_LIMIT = 100
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_FAILURES = (*DATABASE_CONNECTION_ERRORS, SQLAlchemyError)
rate_limit_logger = logging.getLogger("app.rate_limit")


class RateLimitUnavailableError(Exception):
    pass


_INCREMENT_WITH_PRUNE_SQL = text("""
    WITH expired AS (
        DELETE FROM rate_limits WHERE period < :period - 1
    )
    INSERT INTO rate_limits (period, key_hash, hits)
    VALUES (:period, :key, 1)
    ON CONFLICT (period, key_hash)
    DO UPDATE SET hits = rate_limits.hits + 1
    RETURNING hits
""")

_INCREMENT_ONLY_SQL = text("""
    INSERT INTO rate_limits (period, key_hash, hits)
    VALUES (:period, :key, 1)
    ON CONFLICT (period, key_hash)
    DO UPDATE SET hits = rate_limits.hits + 1
    RETURNING hits
""")


class PostgresCounter:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        self._last_pruned_window: int | None = None

    async def __call__(self, key: str, window: int) -> int:
        should_prune = (
            self._last_pruned_window is None or window > self._last_pruned_window
        )
        statement = _INCREMENT_WITH_PRUNE_SQL if should_prune else _INCREMENT_ONLY_SQL
        async with self.sessions.begin() as session:
            result = await session.execute(
                statement,
                {"period": window, "key": key},
            )
            hits = int(result.scalar_one())
        if should_prune and (
            self._last_pruned_window is None or window > self._last_pruned_window
        ):
            self._last_pruned_window = window
        return hits


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_at: int
    retry_after: int | None

    @property
    def headers(self) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_at),
        }
        if self.retry_after is not None:
            headers["Retry-After"] = str(self.retry_after)
        return headers


class RateLimiter(Protocol):
    async def check(self, api_key: str) -> RateLimitDecision | None: ...


class ApiKeyRateLimiter:
    def __init__(
        self,
        increment: Callable[[str, int], Awaitable[int]],
        *,
        clock: Callable[[], float] = time.time,
        fail_open: bool = True,
    ) -> None:
        self._increment = increment
        self._clock = clock
        self._fail_open = fail_open

    async def check(self, api_key: str) -> RateLimitDecision | None:
        now = int(self._clock())
        window = now // RATE_LIMIT_WINDOW_SECONDS
        key = hashlib.sha256(api_key.encode()).hexdigest()
        try:
            count = await self._increment(key, window)
        except RATE_LIMIT_FAILURES as exception:
            rate_limit_logger.warning(
                "rate_limit_unavailable",
                extra={
                    "event": "rate_limit_unavailable",
                    "dependency": "database",
                    "exception_type": type(exception).__name__,
                },
            )
            if not self._fail_open:
                raise RateLimitUnavailableError from exception
            return None

        reset_at = (window + 1) * RATE_LIMIT_WINDOW_SECONDS
        remaining = max(0, RATE_LIMIT - count)
        allowed = count <= RATE_LIMIT
        return RateLimitDecision(
            allowed=allowed,
            limit=RATE_LIMIT,
            remaining=remaining,
            reset_at=reset_at,
            retry_after=None if allowed else max(1, reset_at - now),
        )


async def get_rate_limiter(request: Request) -> RateLimiter:
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        raise AppError(
            503,
            "SERVICE_UNAVAILABLE",
            "A required service is unavailable",
        )
    return cast(RateLimiter, limiter)


async def enforce_rate_limit(
    api_key: Annotated[str | None, Security(api_key_header)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    request: Request,
    response: Response,
) -> None:
    if not api_key:
        return
    started_at = time.perf_counter()
    try:
        decision = await limiter.check(api_key)
    except RateLimitUnavailableError:
        raise AppError(
            503,
            "SERVICE_UNAVAILABLE",
            "A required service is unavailable",
        ) from None
    finally:
        request.state.rate_limit_ms = round(
            (time.perf_counter() - started_at) * 1000, 3
        )
    if decision is None:
        return
    headers = decision.headers
    response.headers.update(headers)
    if not decision.allowed:
        raise AppError(
            429,
            "RATE_LIMIT_EXCEEDED",
            "Rate limit exceeded",
            headers=headers,
        )
