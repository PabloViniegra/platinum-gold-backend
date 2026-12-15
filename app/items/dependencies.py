from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.items.cache import CachedItemRepository, CatalogCache
from app.items.repository import ItemRepository, SqlAlchemyItemRepository


async def get_item_repository(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ItemRepository:
    repository = SqlAlchemyItemRepository(session)
    cache = cast(
        CatalogCache | None,
        getattr(request.app.state, "catalog_cache", None),
    )
    if cache is None or not cache.enabled:
        return repository

    def record_cache_access(hit: bool) -> None:
        request.state.catalog_cache_hit = hit

    return CachedItemRepository(
        repository,
        cache,
        on_cache_access=record_cache_access,
    )
