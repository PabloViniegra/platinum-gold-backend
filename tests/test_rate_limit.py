from unittest.mock import AsyncMock, MagicMock

import pytest

from app.auth.rate_limit import (
    ApiKeyRateLimiter,
    PostgresCounter,
    RateLimitUnavailableError,
)


class FakeCounter:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def __call__(self, key: str, window: int) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]


async def failing_counter(key: str, window: int) -> int:
    raise OSError("database unavailable")


@pytest.mark.asyncio
async def test_rate_limiter_allows_100_requests_and_rejects_the_101st() -> None:
    limiter = ApiKeyRateLimiter(FakeCounter(), clock=lambda: 1_000)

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
    counter = FakeCounter()
    limiter = ApiKeyRateLimiter(counter, clock=lambda: 1_000)

    first = await limiter.check("ak_first")
    second = await limiter.check("ak_second")

    assert first is not None and first.remaining == 99
    assert second is not None and second.remaining == 99
    assert len(counter.counts) == 2
    assert all("ak_" not in key for key in counter.counts)


@pytest.mark.asyncio
async def test_rate_limiter_fails_open_when_counter_is_unavailable() -> None:
    limiter = ApiKeyRateLimiter(failing_counter, clock=lambda: 1_000)

    decision = await limiter.check("ak_valid")

    assert decision is None


@pytest.mark.asyncio
async def test_rate_limiter_fails_closed_when_configured() -> None:
    limiter = ApiKeyRateLimiter(
        failing_counter,
        clock=lambda: 1_000,
        fail_open=False,
    )

    with pytest.raises(RateLimitUnavailableError):
        await limiter.check("ak_valid")


@pytest.mark.asyncio
async def test_postgres_counter_only_prunes_on_new_window() -> None:
    executed_sql: list[str] = []

    async def fake_execute(statement: object, params: dict[str, object]) -> MagicMock:
        executed_sql.append(str(statement))
        result = MagicMock()
        result.scalar_one.return_value = len(executed_sql)
        return result

    session = MagicMock()
    session.execute = AsyncMock(side_effect=fake_execute)
    sessions = MagicMock()
    sessions.begin.return_value.__aenter__.return_value = session
    sessions.begin.return_value.__aexit__.return_value = None

    counter = PostgresCounter(sessions)

    assert await counter("key-1", 100) == 1
    assert await counter("key-1", 100) == 2
    assert await counter("key-2", 100) == 3
    assert await counter("key-1", 101) == 4
    assert await counter("key-1", 101) == 5

    assert "DELETE FROM rate_limits" in executed_sql[0]
    assert "DELETE FROM rate_limits" not in executed_sql[1]
    assert "DELETE FROM rate_limits" not in executed_sql[2]
    assert "DELETE FROM rate_limits" in executed_sql[3]
    assert "DELETE FROM rate_limits" not in executed_sql[4]
