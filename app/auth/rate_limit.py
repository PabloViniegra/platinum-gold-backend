import hashlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Protocol, cast

from fastapi import Depends, Request, Response, Security
from redis.exceptions import RedisError

from app.auth.dependencies import api_key_header
from app.core.exceptions import AppError

RATE_LIMIT = 100
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_SCRIPT = """
local count = redis.call("INCR", KEYS[1])
if count == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
return count
"""
RATE_LIMIT_FAILURES = (OSError, TimeoutError, RedisError)
rate_limit_logger = logging.getLogger("app.rate_limit")


class RateLimitUnavailableError(Exception):
    pass


class RateLimitRedis(Protocol):
    def eval(
        self,
        script: str,
        number_of_keys: int,
        *keys_and_args: str,
    ) -> Awaitable[int]: ...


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
        redis: RateLimitRedis,
        *,
        clock: Callable[[], float] = time.time,
        fail_open: bool = True,
    ) -> None:
        self._redis = redis
        self._clock = clock
        self._fail_open = fail_open

    async def check(self, api_key: str) -> RateLimitDecision | None:
        now = int(self._clock())
        window = now // RATE_LIMIT_WINDOW_SECONDS
        key = self._key(api_key, window)
        try:
            count = await self._redis.eval(
                RATE_LIMIT_SCRIPT,
                1,
                key,
                str(RATE_LIMIT_WINDOW_SECONDS),
            )
        except RATE_LIMIT_FAILURES as exception:
            rate_limit_logger.warning(
                "rate_limit_unavailable",
                extra={
                    "event": "rate_limit_unavailable",
                    "dependency": "redis",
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

    @staticmethod
    def _key(api_key: str, window: int) -> str:
        digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        return f"rate:v1:{digest}:{window}"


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
    response: Response,
) -> None:
    if not api_key:
        return
    try:
        decision = await limiter.check(api_key)
    except RateLimitUnavailableError:
        raise AppError(
            503,
            "SERVICE_UNAVAILABLE",
            "A required service is unavailable",
        ) from None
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
