import hashlib
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response

from app.auth.dependencies import require_scopes
from app.auth.rate_limit import enforce_rate_limit
from app.core.exceptions import ErrorResponse
from app.items.dependencies import get_item_repository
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
        Depends(enforce_rate_limit),
        Depends(require_scopes("api:access")),
    ],
)

meta_router = APIRouter(
    prefix="/v1",
    tags=["meta"],
    dependencies=[
        Depends(enforce_rate_limit),
        Depends(require_scopes("api:access")),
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
ITEM_CACHE_HEADERS = {
    "ETag": {
        "description": "Weak validator for the item representation",
        "schema": {"type": "string"},
    },
    "Cache-Control": {
        "description": "Shared cache for 30 seconds per API key",
        "schema": {"type": "string"},
    },
}
ITEM_BY_ID_RESPONSES = {
    **ITEM_RESPONSES,
    200: {"headers": {**RATE_LIMIT_SUCCESS_HEADERS, **ITEM_CACHE_HEADERS}},
    304: {
        "description": "The item representation has not changed",
        "headers": {**RATE_LIMIT_SUCCESS_HEADERS, **ITEM_CACHE_HEADERS},
    },
}


async def get_item_service(
    repository: Annotated[ItemRepository, Depends(get_item_repository)],
) -> ItemService:
    return ItemService(repository)


def cache_catalog(response: Response) -> None:
    response.headers["Vary"] = "X-API-Key"
    response.headers["Cache-Control"] = (
        "public, max-age=0, s-maxage=30, must-revalidate, stale-if-error=0"
    )


@router.head("", response_model=None)
@router.get("", response_model=ItemListResponse, responses=LIST_RESPONSES)
async def list_items(
    response: Response,
    params: Annotated[ItemListParams, Depends()],
    service: Annotated[ItemService, Depends(get_item_service)],
) -> ItemListResponse:
    cache_catalog(response)
    return await service.list_items(params)


@router.head("/random", response_model=None)
@router.get("/random", response_model=ItemResponse, responses=ITEM_RESPONSES)
async def get_random_item(
    params: Annotated[ItemFilterParams, Depends()],
    service: Annotated[ItemService, Depends(get_item_service)],
) -> ItemResponse:
    return await service.get_random(params)


@router.head("/{item_id}", response_model=None)
@router.get(
    "/{item_id}",
    response_model=ItemResponse,
    responses=ITEM_BY_ID_RESPONSES,
)
async def get_item(
    item_id: Annotated[int, Path(gt=0)],
    request: Request,
    response: Response,
    service: Annotated[ItemService, Depends(get_item_service)],
) -> Response:
    item = await service.get_by_game_id(item_id)
    representation = item.model_dump_json(by_alias=True).encode("utf-8")
    etag = representation_etag(representation)
    response.headers["ETag"] = etag
    cache_catalog(response)
    headers = dict(response.headers)
    if if_none_match_matches(request.headers.get("if-none-match"), etag):
        headers.pop("content-length", None)
        return Response(status_code=304, headers=headers)
    return Response(
        content=representation,
        media_type="application/json",
        headers=headers,
    )


@meta_router.head("/meta", response_model=None)
@meta_router.get(
    "/meta",
    response_model=MetaResponse,
    responses=PROTECTED_RESPONSES,
)
async def get_meta(
    response: Response,
    request: Request,
    service: Annotated[ItemService, Depends(get_item_service)],
) -> MetaResponse:
    cache_catalog(response)
    return await service.get_meta(request.app.version)


def representation_etag(representation: bytes) -> str:
    digest = hashlib.sha256(representation).hexdigest()
    return f'W/"{digest}"'


def if_none_match_matches(header_value: str | None, etag: str) -> bool:
    if header_value is None:
        return False
    opaque_tag = etag.removeprefix("W/")
    return any(
        candidate.strip() == "*" or candidate.strip().removeprefix("W/") == opaque_tag
        for candidate in header_value.split(",")
    )
