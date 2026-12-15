import asyncio
import logging
from dataclasses import dataclass
from typing import cast

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import DATABASE_CONNECTION_ERRORS

logger = logging.getLogger("app.health")


@dataclass(frozen=True)
class ReadinessResult:
    database: bool

    @property
    def is_ready(self) -> bool:
        return self.database


class ReadinessChecks:
    def __init__(
        self,
        database_engine: AsyncEngine,
        timeout: float,
    ) -> None:
        self.database_engine = database_engine
        self.timeout = timeout

    async def run(self) -> ReadinessResult:
        return ReadinessResult(database=await self._database_is_ready())

    async def _database_is_ready(self) -> bool:
        try:
            async with asyncio.timeout(self.timeout):
                async with self.database_engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
        except (*DATABASE_CONNECTION_ERRORS, SQLAlchemyError) as exception:
            self._log_failure("database", exception)
            return False
        return True

    @staticmethod
    def _log_failure(dependency: str, exception: Exception) -> None:
        logger.warning(
            "readiness_check_failed",
            extra={
                "event": "readiness_check_failed",
                "dependency": dependency,
                "exception_type": type(exception).__name__,
            },
        )


def get_readiness_checks(request: Request) -> ReadinessChecks:
    settings = cast(Settings, request.app.state.settings)
    return ReadinessChecks(
        database_engine=cast(AsyncEngine, request.app.state.database_engine),
        timeout=settings.dependency_timeout_seconds,
    )
