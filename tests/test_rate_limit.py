import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.auth.rate_limit import ApiKeyRateLimiter, RateLimitUnavailableError


class FakeRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def eval(
        self,
        script: str,
        number_of_keys: int,
        *keys_and_args: str,
    ) -> int:
        key = keys_and_args[0]
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]


class FailingRedis:
    async def eval(
        self,
        script: str,
        number_of_keys: int,
        *keys_and_args: str,
    ) -> int:
        raise RedisConnectionError("redis unavailable")


@pytest.mark.asyncio
async def test_rate_limiter_allows_100_requests_and_rejects_the_101st() -> None:
    limiter = ApiKeyRateLimiter(FakeRedis(), clock=lambda: 1_000)

    decisions = [await limiter.check("ak_valid") for _ in range(101)]

    assert all(decision is not None for decision in decisions)
    assert all(decision.allowed for decision in decisions[:100] if decision)
    rejected = decisions[100]
    assert rejected is not None
    assert rejected.allowed is False
    assert rejected.limit == 100
    assert rejected.remaining == 0
    assert rejected.reset_at == 1_020
    assert rejected.retry_after == 20


@pytest.mark.asyncio
async def test_rate_limiter_isolates_api_keys_without_storing_them() -> None:
    redis = FakeRedis()
    limiter = ApiKeyRateLimiter(redis, clock=lambda: 1_000)

    first = await limiter.check("ak_first")
    second = await limiter.check("ak_second")

    assert first is not None and first.remaining == 99
    assert second is not None and second.remaining == 99
    assert len(redis.counts) == 2
    assert all("ak_" not in key for key in redis.counts)


@pytest.mark.asyncio
async def test_rate_limiter_fails_open_when_redis_is_unavailable() -> None:
    limiter = ApiKeyRateLimiter(FailingRedis(), clock=lambda: 1_000)

    decision = await limiter.check("ak_valid")

    assert decision is None


@pytest.mark.asyncio
async def test_rate_limiter_fails_closed_when_configured() -> None:
    limiter = ApiKeyRateLimiter(
        FailingRedis(),
        clock=lambda: 1_000,
        fail_open=False,
    )

    with pytest.raises(RateLimitUnavailableError):
        await limiter.check("ak_valid")
