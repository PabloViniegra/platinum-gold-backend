from typing import cast

import pytest
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.items.repository import SqlAlchemyItemRepository


class FailingSession:
    async def execute(self, statement: object) -> object:
        raise ConnectionRefusedError("database is unavailable")


class RaisingSession:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def execute(self, statement: object) -> object:
        raise self.error


@pytest.mark.asyncio
async def test_repository_maps_connection_failure_to_service_unavailable() -> None:
    repository = SqlAlchemyItemRepository(cast(AsyncSession, FailingSession()))

    with pytest.raises(AppError) as caught:
        await repository.count_items(
            search=None,
            quality=None,
            item_type=None,
            version=None,
        )

    assert caught.value.status_code == 503
    assert caught.value.code == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_repository_maps_wrapped_connection_failure_to_service_unavailable() -> (
    None
):
    database_error = OperationalError(
        "SELECT",
        {},
        ConnectionRefusedError("database is unavailable"),
    )
    repository = SqlAlchemyItemRepository(
        RaisingSession(database_error),  # type: ignore[arg-type]
    )

    with pytest.raises(AppError) as caught:
        await repository.count_items(
            search=None,
            quality=None,
            item_type=None,
            version=None,
        )

    assert caught.value.status_code == 503
    assert caught.value.code == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_repository_propagates_non_operational_sqlalchemy_error() -> None:
    database_error = SQLAlchemyError("invalid query")
    repository = SqlAlchemyItemRepository(
        RaisingSession(database_error),  # type: ignore[arg-type]
    )

    with pytest.raises(SQLAlchemyError, match="invalid query"):
        await repository.count_items(
            search=None,
            quality=None,
            item_type=None,
            version=None,
        )


@pytest.mark.asyncio
async def test_repository_propagates_non_connection_operational_error() -> None:
    database_error = OperationalError(
        "SELECT",
        {},
        ValueError("invalid query"),
    )
    repository = SqlAlchemyItemRepository(
        RaisingSession(database_error),  # type: ignore[arg-type]
    )

    with pytest.raises(OperationalError, match="invalid query"):
        await repository.count_items(
            search=None,
            quality=None,
            item_type=None,
            version=None,
        )
