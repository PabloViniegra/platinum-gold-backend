from app.core.exceptions import AppError
from app.items.repository import ItemRecord, ItemRepository
from app.items.schemas import (
    ItemFilterParams,
    ItemListParams,
    ItemListResponse,
    ItemResponse,
    MetaResponse,
    SpriteResponse,
)


class ItemService:
    def __init__(self, repository: ItemRepository) -> None:
        self._repository = repository

    async def get_by_game_id(self, game_id: int) -> ItemResponse:
        item = await self._repository.get_by_game_id(game_id)
        if item is None:
            raise AppError(404, "ITEM_NOT_FOUND", f"Item {game_id} does not exist")
        return to_item_response(item)

    async def list_items(self, params: ItemListParams) -> ItemListResponse:
        items, total = await self._repository.list_items_with_total(
            search=params.search,
            quality=params.quality,
            item_type=params.type,
            version=params.version,
            sort=params.sort,
            order=params.order,
            limit=params.limit,
            offset=params.offset,
        )
        return ItemListResponse(
            items=[to_item_response(item) for item in items],
            total=total,
            limit=params.limit,
            offset=params.offset,
        )

    async def get_random(self, params: ItemFilterParams) -> ItemResponse:
        item = await self._repository.get_random(
            search=params.search,
            quality=params.quality,
            item_type=params.type,
            version=params.version,
        )
        if item is None:
            raise AppError(
                404,
                "ITEM_NOT_FOUND",
                "No item matches the given filters",
            )
        return to_item_response(item)

    async def get_meta(self, api_version: str) -> MetaResponse:
        catalog_meta = await self._repository.get_catalog_meta()
        metadata = catalog_meta.metadata
        return MetaResponse(
            api_version=api_version,
            dataset_version=None if metadata is None else metadata.dataset_version,
            game_version=None if metadata is None else metadata.game_version,
            last_sync=None if metadata is None else metadata.last_sync,
            items=catalog_meta.items,
        )


def to_item_response(item: ItemRecord) -> ItemResponse:
    sprite = item.sprite
    return ItemResponse(
        game_id=item.game_id,
        name=item.name,
        description=item.description,
        quality=item.quality,
        type=item.item_type,
        recharge_time=item.recharge_time,
        image_url=item.image_url,
        sprite=(
            None
            if sprite is None
            else SpriteResponse(
                x=sprite.x,
                y=sprite.y,
                width=sprite.width,
                height=sprite.height,
            )
        ),
        introduced_in_version=item.introduced_in_version,
    )
