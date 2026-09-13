from typing import cast

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.repository import SqlAlchemyIngestionRepository


class RaisingSession:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def execute(self, statement: object) -> object:
        raise self.error


@pytest.mark.asyncio
async def test_ingestion_repository_propagates_non_operational_sqlalchemy_error() -> (
    None
):
    database_error = SQLAlchemyError("invalid query")
    repository = SqlAlchemyIngestionRepository(
        cast(AsyncSession, RaisingSession(database_error)),
    )

    with pytest.raises(SQLAlchemyError, match="invalid query"):
        await repository.get_last_sync()
