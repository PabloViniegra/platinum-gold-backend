import asyncio
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.items.repository import (
    CatalogMetaRecord,
    DatasetMetadataRecord,
    ItemRecord,
)

DEFAULT_CATALOG_CACHE_TTL_SECONDS = 300.0


class CatalogLoader(Protocol):
    async def list_all_items(self) -> list[ItemRecord]: ...

    async def get_dataset_metadata(self) -> DatasetMetadataRecord | None: ...


@dataclass(frozen=True)
class CatalogSnapshot:
    items: tuple[ItemRecord, ...]
    by_game_id: dict[int, ItemRecord]
    metadata: DatasetMetadataRecord | None
    expires_at: float


class CatalogCache:
    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_CATALOG_CACHE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._snapshot: CatalogSnapshot | None = None
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return self._ttl_seconds > 0

    async def get_snapshot(
        self,
        loader: CatalogLoader,
    ) -> tuple[CatalogSnapshot, bool]:
        now = self._clock()
        snapshot = self._snapshot
        if snapshot is not None and now < snapshot.expires_at:
            return snapshot, True

        async with self._lock:
            now = self._clock()
            snapshot = self._snapshot
            if snapshot is not None and now < snapshot.expires_at:
                return snapshot, True

            items_list = await loader.list_all_items()
            metadata = await loader.get_dataset_metadata()
            items = tuple(items_list)
            snapshot = CatalogSnapshot(
                items=items,
                by_game_id={item.game_id: item for item in items},
                metadata=metadata,
                expires_at=self._clock() + self._ttl_seconds,
            )
            self._snapshot = snapshot
            return snapshot, False


class CachedItemRepository:
    def __init__(
        self,
        loader: CatalogLoader,
        cache: CatalogCache,
        *,
        on_cache_access: Callable[[bool], None] | None = None,
    ) -> None:
        self._loader = loader
        self._cache = cache
        self._on_cache_access = on_cache_access

    async def _snapshot(self) -> CatalogSnapshot:
        snapshot, hit = await self._cache.get_snapshot(self._loader)
        if self._on_cache_access is not None:
            self._on_cache_access(hit)
        return snapshot

    async def get_catalog_meta(self) -> CatalogMetaRecord:
        snapshot = await self._snapshot()
        return CatalogMetaRecord(
            items=len(snapshot.items),
            metadata=snapshot.metadata,
        )

    async def get_by_game_id(self, game_id: int) -> ItemRecord | None:
        snapshot = await self._snapshot()
        return snapshot.by_game_id.get(game_id)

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
        items, _ = await self.list_items_with_total(
            search=search,
            quality=quality,
            item_type=item_type,
            version=version,
            sort=sort,
            order=order,
            limit=limit,
            offset=offset,
        )
        return items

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
        snapshot = await self._snapshot()
        filtered = filter_items(
            snapshot.items,
            search=search,
            quality=quality,
            item_type=item_type,
            version=version,
        )
        sorted_items = sort_items(filtered, sort=sort, order=order)
        return sorted_items[offset : offset + limit], len(sorted_items)

    async def count_items(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> int:
        snapshot = await self._snapshot()
        return len(
            filter_items(
                snapshot.items,
                search=search,
                quality=quality,
                item_type=item_type,
                version=version,
            )
        )

    async def get_random(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> ItemRecord | None:
        snapshot = await self._snapshot()
        filtered = filter_items(
            snapshot.items,
            search=search,
            quality=quality,
            item_type=item_type,
            version=version,
        )
        if not filtered:
            return None
        return random.choice(filtered)


def filter_items(
    items: tuple[ItemRecord, ...],
    *,
    search: str | None,
    quality: int | None,
    item_type: str | None,
    version: str | None,
) -> list[ItemRecord]:
    needle = search.casefold() if search is not None else None
    result: list[ItemRecord] = []
    for item in items:
        if quality is not None and item.quality != quality:
            continue
        if item_type is not None and item.item_type != item_type:
            continue
        if version is not None and item.introduced_in_version != version:
            continue
        if needle is not None and needle not in item.name.casefold():
            continue
        result.append(item)
    return result


def sort_items(
    items: list[ItemRecord],
    *,
    sort: str,
    order: str,
) -> list[ItemRecord]:
    descending = order == "desc"
    if sort == "game_id":
        items.sort(key=lambda item: item.game_id, reverse=descending)
        return items

    items.sort(key=lambda item: item.game_id)
    if sort == "name":
        items.sort(key=lambda item: item.name, reverse=descending)
        return items

    if descending:
        items.sort(
            key=lambda item: (
                item.quality is not None,
                -(item.quality if item.quality is not None else 0),
            )
        )
    else:
        items.sort(
            key=lambda item: (
                item.quality is None,
                item.quality if item.quality is not None else 0,
            )
        )
    return items
