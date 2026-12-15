from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, cast

from sqlalchemy import Select, func, select
from sqlalchemy.engine import Result, Row
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import is_database_unavailable
from app.core.exceptions import AppError
from app.items.models import Item
from app.meta.models import DatasetMetadata

SORT_COLUMNS = {
    "name": Item.name,
    "quality": Item.quality,
    "game_id": Item.game_id,
}

ITEM_COLUMNS = (
    Item.game_id,
    Item.name,
    Item.description,
    Item.quality,
    Item.item_type,
    Item.recharge_time,
    Item.image_url,
    Item.introduced_in_version,
    Item.sprite_x,
    Item.sprite_y,
    Item.sprite_width,
    Item.sprite_height,
)


@dataclass(frozen=True)
class SpriteRecord:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class ItemRecord:
    game_id: int
    name: str
    description: str
    quality: int | None
    item_type: str | None
    recharge_time: str | None
    image_url: str
    introduced_in_version: str | None
    sprite: SpriteRecord | None = None


@dataclass(frozen=True)
class DatasetMetadataRecord:
    dataset_version: str
    game_version: str | None
    last_sync: datetime


@dataclass(frozen=True)
class CatalogMetaRecord:
    items: int
    metadata: DatasetMetadataRecord | None


class ItemRepository(Protocol):
    async def get_catalog_meta(self) -> CatalogMetaRecord: ...

    async def get_by_game_id(self, game_id: int) -> ItemRecord | None: ...

    async def list_items(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
        sort: str,
        order: str,
        limit: int,
        offset: int,
    ) -> list[ItemRecord]: ...

    async def list_items_with_total(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
        sort: str,
        order: str,
        limit: int,
        offset: int,
    ) -> tuple[list[ItemRecord], int]: ...

    async def count_items(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> int: ...

    async def get_random(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> ItemRecord | None: ...


class SqlAlchemyItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_catalog_meta(self) -> CatalogMetaRecord:
        item_count_subquery = (
            select(func.count().label("total")).select_from(Item).subquery()
        )
        statement = select(
            item_count_subquery.c.total,
            DatasetMetadata.dataset_version,
            DatasetMetadata.game_version,
            DatasetMetadata.last_sync,
        ).select_from(
            item_count_subquery.outerjoin(
                DatasetMetadata,
                DatasetMetadata.id == 1,
            )
        )
        result = await self._execute(statement)
        total, dataset_version_value, game_version_value, last_sync_value = result.one()
        metadata = (
            None
            if dataset_version_value is None
            else DatasetMetadataRecord(
                dataset_version=cast(str, dataset_version_value),
                game_version=cast(str | None, game_version_value),
                last_sync=cast(datetime, last_sync_value),
            )
        )
        return CatalogMetaRecord(items=int(total), metadata=metadata)

    async def get_dataset_metadata(self) -> DatasetMetadataRecord | None:
        result = await self._execute(
            select(
                DatasetMetadata.dataset_version,
                DatasetMetadata.game_version,
                DatasetMetadata.last_sync,
            ).where(DatasetMetadata.id == 1)
        )
        row = result.one_or_none()
        if row is None:
            return None
        dataset_version_value, game_version_value, last_sync_value = row
        return DatasetMetadataRecord(
            dataset_version=cast(str, dataset_version_value),
            game_version=cast(str | None, game_version_value),
            last_sync=cast(datetime, last_sync_value),
        )

    async def get_by_game_id(self, game_id: int) -> ItemRecord | None:
        result = await self._execute(
            select(*ITEM_COLUMNS).where(Item.game_id == game_id),
        )
        row = result.one_or_none()
        return None if row is None else row_to_record(row)

    async def list_all_items(self) -> list[ItemRecord]:
        result = await self._execute(
            select(*ITEM_COLUMNS).order_by(Item.game_id.asc()),
        )
        return [row_to_record(row) for row in result.all()]

    async def list_items(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
        sort: str,
        order: str,
        limit: int,
        offset: int,
    ) -> list[ItemRecord]:
        column = SORT_COLUMNS[sort]
        ordered = column.desc() if order == "desc" else column.asc()
        statement = (
            apply_filters(select(*ITEM_COLUMNS), search, quality, item_type, version)
            .order_by(ordered, Item.game_id.asc())
            .offset(offset)
            .limit(limit)
        )
        result = await self._execute(statement)
        return [row_to_record(row) for row in result.all()]

    async def list_items_with_total(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
        sort: str,
        order: str,
        limit: int,
        offset: int,
    ) -> tuple[list[ItemRecord], int]:
        column = SORT_COLUMNS[sort]
        ordered = column.desc() if order == "desc" else column.asc()
        total_column = func.count().over().label("total_count")
        statement = (
            apply_filters(
                select(*ITEM_COLUMNS, total_column),
                search,
                quality,
                item_type,
                version,
            )
            .order_by(ordered, Item.game_id.asc())
            .offset(offset)
            .limit(limit)
        )
        result = await self._execute(statement)
        rows = result.all()
        if not rows:
            if offset > 0 or limit == 0:
                total = await self.count_items(
                    search=search,
                    quality=quality,
                    item_type=item_type,
                    version=version,
                )
                return [], total
            return [], 0
        total = int(rows[0][-1])
        return [row_to_record(row) for row in rows], total

    async def count_items(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> int:
        statement = apply_filters(
            select(func.count()).select_from(Item),
            search,
            quality,
            item_type,
            version,
        )
        result = await self._execute(statement)
        return int(result.scalar_one())

    async def get_random(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> ItemRecord | None:
        statement = (
            apply_filters(select(*ITEM_COLUMNS), search, quality, item_type, version)
            .order_by(func.random())
            .limit(1)
        )
        result = await self._execute(statement)
        row = result.one_or_none()
        return None if row is None else row_to_record(row)

    async def _execute(self, statement: Select[Any]) -> Result[Any]:
        try:
            return await self._session.execute(statement)
        except (OSError, TimeoutError) as exc:
            raise AppError(
                503,
                "SERVICE_UNAVAILABLE",
                "A required service is unavailable",
            ) from exc
        except SQLAlchemyError as exc:
            if not is_database_unavailable(exc):
                raise
            raise AppError(
                503,
                "SERVICE_UNAVAILABLE",
                "A required service is unavailable",
            ) from exc


def row_to_record(row: Row[Any]) -> ItemRecord:
    (
        game_id,
        name,
        description,
        quality,
        item_type,
        recharge_time,
        image_url,
        introduced_in_version,
        sprite_x,
        sprite_y,
        sprite_width,
        sprite_height,
    ) = row[: len(ITEM_COLUMNS)]
    sprite = (
        None
        if (
            sprite_x is None
            or sprite_y is None
            or sprite_width is None
            or sprite_height is None
        )
        else SpriteRecord(
            x=sprite_x,
            y=sprite_y,
            width=sprite_width,
            height=sprite_height,
        )
    )
    return ItemRecord(
        game_id=game_id,
        name=name,
        description=description,
        quality=quality,
        item_type=item_type,
        recharge_time=recharge_time,
        image_url=image_url,
        introduced_in_version=introduced_in_version,
        sprite=sprite,
    )


def apply_filters(
    statement: Select[Any],
    search: str | None,
    quality: int | None,
    item_type: str | None,
    version: str | None,
) -> Select[Any]:
    if search is not None:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        statement = statement.where(Item.name.ilike(f"%{escaped}%", escape="\\"))
    if quality is not None:
        statement = statement.where(Item.quality == quality)
    if item_type is not None:
        statement = statement.where(Item.item_type == item_type)
    if version is not None:
        statement = statement.where(Item.introduced_in_version == version)
    return statement
