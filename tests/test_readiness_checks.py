import asyncio
from typing import cast

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.health.checks import ReadinessChecks


class FakeConnection:
    def __init__(
        self,
        error: Exception | None = None,
        delay: float = 0,
    ) -> None:
        self.error = error
        self.delay = delay

    async def __aenter__(self) -> "FakeConnection":
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def execute(self, _statement: object) -> None:
        return None


class FakeEngine:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    def connect(self) -> FakeConnection:
        return self.connection


def build_checks(
    connection: FakeConnection | None = None,
    timeout: float = 0.1,
) -> ReadinessChecks:
    return ReadinessChecks(
        database_engine=cast(AsyncEngine, FakeEngine(connection or FakeConnection())),
        timeout=timeout,
    )


@pytest.mark.asyncio
async def test_readiness_checks_report_healthy_dependencies() -> None:
    result = await build_checks().run()

    assert result.database is True


@pytest.mark.asyncio
async def test_readiness_checks_convert_expected_failures_to_down() -> None:
    database_error = OperationalError("SELECT 1", {}, Exception("connection"))

    result = await build_checks(
        connection=FakeConnection(error=database_error),
    ).run()

    assert result.database is False


@pytest.mark.asyncio
async def test_readiness_checks_enforce_timeout() -> None:
    result = await build_checks(
        connection=FakeConnection(delay=0.05),
        timeout=0.001,
    ).run()

    assert result.database is False


@pytest.mark.asyncio
async def test_readiness_checks_do_not_hide_programming_errors() -> None:
    checks = build_checks(connection=FakeConnection(error=RuntimeError("bug")))

    with pytest.raises(RuntimeError, match="bug"):
        await checks.run()
