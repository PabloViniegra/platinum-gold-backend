from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

MAX_SEARCH_LENGTH = 100
MAX_TYPE_LENGTH = 32
MAX_VERSION_LENGTH = 64
MAX_OFFSET = 10_000


class SpriteResponse(BaseModel):
    x: int
    y: int
    width: int
    height: int


class ItemResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    game_id: int
    name: str
    description: str
    quality: int | None
    type: str | None
    recharge_time: str | None
    image_url: str
    sprite: SpriteResponse | None
    introduced_in_version: str | None


class ItemFilterParams(BaseModel):
    search: str | None = Field(default=None, max_length=MAX_SEARCH_LENGTH)
    quality: int | None = Field(default=None, ge=0, le=4)
    type: str | None = Field(default=None, max_length=MAX_TYPE_LENGTH)
    version: str | None = Field(default=None, max_length=MAX_VERSION_LENGTH)


class ItemListParams(ItemFilterParams):
    sort: Literal["name", "quality", "game_id"] = "name"
    order: Literal["asc", "desc"] = "asc"
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=MAX_OFFSET)


class ItemListResponse(BaseModel):
    items: list[ItemResponse]
    total: int
    limit: int
    offset: int


class MetaResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    api_version: str
    dataset_version: str | None
    game_version: str | None
    last_sync: datetime | None
    items: int
