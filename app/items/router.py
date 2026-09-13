from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request

from app.auth.dependencies import require_scopes
from app.auth.rate_limit import enforce_rate_limit
from app.core.exceptions import ErrorResponse
from app.items.cache import ItemCache
from app.items.dependencies import get_item_cache, get_item_repository
from app.items.repository import ItemRepository
from app.items.schemas import (
    ItemFilterParams,
    ItemListParams,
    ItemListResponse,
    ItemResponse,
    MetaResponse,
)
from app.items.service import ItemService

router = APIRouter(
    prefix="/v1/items",
    tags=["items"],
    dependencies=[
        Depends(require_scopes("api:access")),
        Depends(enforce_rate_limit),
    ],
)

meta_router = APIRouter(
    prefix="/v1",
    tags=["meta"],
    dependencies=[
        Depends(require_scopes("api:access")),
        Depends(enforce_rate_limit),
    ],
)

RATE_LIMIT_SUCCESS_HEADERS: dict[str, Any] = {
    "X-RateLimit-Limit": {
        "description": "Maximum requests allowed in the current window",
        "schema": {"type": "integer"},
    },
    "X-RateLimit-Remaining": {
        "description": "Requests remaining in the current window",
        "schema": {"type": "integer"},
    },
    "X-RateLimit-Reset": {
        "description": "Unix timestamp when the current window resets",
        "schema": {"type": "integer"},
    },
}
RATE_LIMIT_ERROR_HEADERS = {
    **RATE_LIMIT_SUCCESS_HEADERS,
    "Retry-After": {
        "description": "Seconds until another request may be attempted",
        "schema": {"type": "integer"},
    },
}
COMMON_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse},
    403: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
    429: {"model": ErrorResponse, "headers": RATE_LIMIT_ERROR_HEADERS},
}
PROTECTED_RESPONSES = {
    **COMMON_ERROR_RESPONSES,
    200: {"headers": RATE_LIMIT_SUCCESS_HEADERS},
}
LIST_RESPONSES = {**PROTECTED_RESPONSES, 422: {"model": ErrorResponse}}
ITEM_RESPONSES = {
    **LIST_RESPONSES,
    404: {"model": ErrorResponse},
}


async def get_item_service(
    repository: Annotated[ItemRepository, Depends(get_item_repository)],
    cache: Annotated[ItemCache, Depends(get_item_cache)],
) -> ItemService:
    return ItemService(repository, cache)


@router.get("", response_model=ItemListResponse, responses=LIST_RESPONSES)
async def list_items(
    params: Annotated[ItemListParams, Depends()],
    service: Annotated[ItemService, Depends(get_item_service)],
) -> ItemListResponse:
    return await service.list_items(params)


@router.get("/random", response_model=ItemResponse, responses=ITEM_RESPONSES)
async def get_random_item(
    params: Annotated[ItemFilterParams, Depends()],
    service: Annotated[ItemService, Depends(get_item_service)],
) -> ItemResponse:
    return await service.get_random(params)


@router.get("/{item_id}", response_model=ItemResponse, responses=ITEM_RESPONSES)
async def get_item(
    item_id: Annotated[int, Path(gt=0)],
    service: Annotated[ItemService, Depends(get_item_service)],
) -> ItemResponse:
    return await service.get_by_game_id(item_id)


@meta_router.get(
    "/meta",
    response_model=MetaResponse,
    responses=PROTECTED_RESPONSES,
)
async def get_meta(
    request: Request,
    service: Annotated[ItemService, Depends(get_item_service)],
) -> MetaResponse:
    return await service.get_meta(request.app.version)
