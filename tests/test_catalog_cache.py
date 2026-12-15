import asyncio
from datetime import UTC, datetime

import pytest

from app.items.cache import CachedItemRepository, CatalogCache
from app.items.repository import DatasetMetadataRecord, ItemRecord


class FakeCatalogLoader:
    def __init__(
        self,
        items: list[ItemRecord],
        metadata: DatasetMetadataRecord | None = None,
        *,
        delay: float = 0.0,
    ) -> None:
        self.items = items
        self.metadata = metadata
        self.delay = delay
        self.load_calls = 0

    async def list_all_items(self) -> list[ItemRecord]:
        self.load_calls += 1
        if self.delay > 0:
            await asyncio.sleep(self.delay)
        return list(self.items)

    async def get_dataset_metadata(self) -> DatasetMetadataRecord | None:
        return self.metadata


ITEMS = [
    ItemRecord(
        game_id=118,
        name="Brimstone",
        description="Laser beam.",
        quality=4,
        item_type="passive",
        recharge_time=None,
        image_url="https://example.com/118.png",
        introduced_in_version="rebirth",
    ),
    ItemRecord(
        game_id=1,
        name="The Sad Onion",
        description="Tears up.",
        quality=3,
        item_type="passive",
        recharge_time=None,
        image_url="https://example.com/1.png",
        introduced_in_version="rebirth",
    ),
    ItemRecord(
        game_id=50,
        name="Brimstone Jr",
        description="Mini laser.",
        quality=None,
        item_type="active",
        recharge_time="4",
        image_url="https://example.com/50.png",
        introduced_in_version="repentance",
    ),
    ItemRecord(
        game_id=20,
        name="Brimstone",
        description="Duplicate name for tiebreaker.",
        quality=4,
        item_type="passive",
        recharge_time=None,
        image_url="https://example.com/20.png",
        introduced_in_version="rebirth",
    ),
]


@pytest.mark.asyncio
async def test_catalog_cache_loads_once_and_expires_after_ttl() -> None:
    now = 100.0
    hits: list[bool] = []
    metadata = DatasetMetadataRecord(
        dataset_version="v1",
        game_version="repentance",
        last_sync=datetime(2026, 8, 26, 10, 30, tzinfo=UTC),
    )
    loader = FakeCatalogLoader(ITEMS, metadata)
    cache = CatalogCache(ttl_seconds=300.0, clock=lambda: now)
    repo = CachedItemRepository(loader, cache, on_cache_access=hits.append)

    item = await repo.get_by_game_id(118)
    meta = await repo.get_catalog_meta()
    random_item = await repo.get_random(
        search="brim",
        quality=4,
        item_type="passive",
        version="rebirth",
    )
    count = await repo.count_items(
        search="brim",
        quality=None,
        item_type=None,
        version=None,
    )

    assert item is not None and item.game_id == 118
    assert meta.items == 4 and meta.metadata == metadata
    assert random_item is not None and random_item.quality == 4
    assert count == 3
    assert loader.load_calls == 1
    assert hits == [False, True, True, True]

    now = 400.0
    await repo.get_by_game_id(1)
    assert loader.load_calls == 2
    assert hits[-1] is False


@pytest.mark.asyncio
async def test_catalog_cache_deduplicates_concurrent_loads() -> None:
    loader = FakeCatalogLoader(ITEMS, delay=0.02)
    cache = CatalogCache(ttl_seconds=300.0)
    repo = CachedItemRepository(loader, cache)

    results = await asyncio.gather(
        repo.get_by_game_id(118),
        repo.get_by_game_id(1),
        repo.get_catalog_meta(),
    )

    assert results[0] is not None
    assert results[1] is not None
    assert loader.load_calls == 1


@pytest.mark.asyncio
async def test_catalog_cache_matches_postgres_sort_and_null_ordering() -> None:
    loader = FakeCatalogLoader(ITEMS)
    cache = CatalogCache(ttl_seconds=300.0)
    repo = CachedItemRepository(loader, cache)

    by_quality_asc, total_asc = await repo.list_items_with_total(
        search=None,
        quality=None,
        item_type=None,
        version=None,
        sort="quality",
        order="asc",
        limit=10,
        offset=0,
    )
    by_quality_desc, total_desc = await repo.list_items_with_total(
        search=None,
        quality=None,
        item_type=None,
        version=None,
        sort="quality",
        order="desc",
        limit=10,
        offset=0,
    )
    by_name_desc, _ = await repo.list_items_with_total(
        search="brimstone",
        quality=4,
        item_type=None,
        version=None,
        sort="name",
        order="desc",
        limit=10,
        offset=0,
    )

    assert total_asc == total_desc == 4
    assert [item.game_id for item in by_quality_asc] == [1, 20, 118, 50]
    assert [item.game_id for item in by_quality_desc] == [50, 20, 118, 1]
    assert [item.game_id for item in by_name_desc] == [20, 118]
