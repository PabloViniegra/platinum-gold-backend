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


class RecordingResult:
    def __init__(self, rows: list[tuple[object, ...]], scalar_value: int = 0) -> None:
        self._rows = rows
        self._scalar_value = scalar_value

    def all(self) -> list[tuple[object, ...]]:
        return self._rows

    def scalar_one(self) -> int:
        return self._scalar_value


class RecordingSession:
    def __init__(self, results: list[RecordingResult]) -> None:
        self._results = list(results)
        self.calls = 0

    async def execute(self, statement: object) -> RecordingResult:
        self.calls += 1
        return self._results.pop(0)


@pytest.mark.asyncio
async def test_list_items_with_total_uses_single_query_when_rows_exist() -> None:
    row = (
        118,
        "Brimstone",
        "Laser beam",
        4,
        "passive",
        None,
        "https://example.com/118.png",
        "rebirth",
        10,
        20,
        32,
        32,
        42,
    )
    session = RecordingSession([RecordingResult([row])])
    repository = SqlAlchemyItemRepository(cast(AsyncSession, session))

    items, total = await repository.list_items_with_total(
        search=None,
        quality=None,
        item_type=None,
        version=None,
        sort="name",
        order="asc",
        limit=20,
        offset=0,
    )

    assert session.calls == 1
    assert total == 42
    assert len(items) == 1
    assert items[0].game_id == 118
    assert items[0].sprite is not None
    assert items[0].sprite.x == 10


@pytest.mark.asyncio
async def test_list_items_with_total_falls_back_to_count_when_offset_exceeds_rows() -> (
    None
):
    session = RecordingSession([RecordingResult([]), RecordingResult([], 5)])
    repository = SqlAlchemyItemRepository(cast(AsyncSession, session))

    items, total = await repository.list_items_with_total(
        search=None,
        quality=None,
        item_type=None,
        version=None,
        sort="name",
        order="asc",
        limit=20,
        offset=20,
    )

    assert session.calls == 2
    assert items == []
    assert total == 5
