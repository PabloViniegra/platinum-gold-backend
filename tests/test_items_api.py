from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth.dependencies import get_api_key_verifier
from app.auth.principal import ApiPrincipal, InvalidApiKeyError
from app.auth.rate_limit import (
    RateLimitDecision,
    RateLimiter,
    RateLimitUnavailableError,
    get_rate_limiter,
)
from app.core.config import Settings
from app.items.dependencies import get_item_repository
from app.items.repository import (
    CatalogMetaRecord,
    DatasetMetadataRecord,
    ItemRecord,
    SpriteRecord,
)
from app.main import create_app


def build_settings() -> Settings:
    return Settings.model_validate(
        {
            "database_url": "postgresql+asyncpg://localhost/isaac_api",
            "clerk_secret_key": None,
        }
    )


class FakeVerifier:
    def __init__(
        self,
        principal: ApiPrincipal,
        error: Exception | None = None,
    ) -> None:
        self.principal = principal
        self.error = error
        self.api_keys: list[str] = []

    async def verify(self, secret: str) -> ApiPrincipal:
        self.api_keys.append(secret)
        if self.error is not None:
            raise self.error
        return self.principal


class FakeRateLimiter:
    def __init__(
        self,
        decision: RateLimitDecision | None = None,
        failure: Exception | None = None,
    ) -> None:
        self.decision = decision
        self.failure = failure
        self.api_keys: list[str] = []

    async def check(self, api_key: str) -> RateLimitDecision | None:
        self.api_keys.append(api_key)
        if self.failure is not None:
            raise self.failure
        return self.decision


class FakeItemRepository:
    def __init__(
        self,
        items: list[ItemRecord] | None = None,
        metadata: DatasetMetadataRecord | None = None,
    ) -> None:
        self.items = items or []
        self.metadata = metadata
        self.get_calls = 0
        self.list_calls = 0
        self.count_calls = 0
        self.random_calls = 0
        self.meta_calls = 0

    async def get_catalog_meta(self) -> CatalogMetaRecord:
        self.meta_calls += 1
        return CatalogMetaRecord(items=len(self.items), metadata=self.metadata)

    async def get_by_game_id(self, game_id: int) -> ItemRecord | None:
        self.get_calls += 1
        return next((item for item in self.items if item.game_id == game_id), None)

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
        self.list_calls += 1
        items = self._filtered(search, quality, item_type, version)
        reverse = order == "desc"
        items.sort(
            key=lambda item: (getattr(item, sort), item.game_id),
            reverse=reverse,
        )
        return items[offset : offset + limit]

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
        self.list_calls += 1
        items = self._filtered(search, quality, item_type, version)
        reverse = order == "desc"
        items.sort(
            key=lambda item: (getattr(item, sort), item.game_id),
            reverse=reverse,
        )
        return items[offset : offset + limit], len(items)

    async def count_items(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> int:
        self.count_calls += 1
        return len(self._filtered(search, quality, item_type, version))

    def _filtered(
        self,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> list[ItemRecord]:
        items = list(self.items)
        if search is not None:
            needle = search.casefold()
            items = [item for item in items if needle in item.name.casefold()]
        if quality is not None:
            items = [item for item in items if item.quality == quality]
        if item_type is not None:
            items = [item for item in items if item.item_type == item_type]
        if version is not None:
            items = [item for item in items if item.introduced_in_version == version]
        return items

    async def get_random(
        self,
        *,
        search: str | None,
        quality: int | None,
        item_type: str | None,
        version: str | None,
    ) -> ItemRecord | None:
        self.random_calls += 1
        items = self._filtered(search, quality, item_type, version)
        return items[0] if items else None


BRIMSTONE = ItemRecord(
    game_id=118,
    name="Brimstone",
    description="Tears are replaced by a laser beam.",
    quality=4,
    item_type="passive",
    recharge_time=None,
    image_url="https://example.com/items.png",
    introduced_in_version="rebirth",
    sprite=SpriteRecord(x=100, y=0, width=50, height=50),
)

BRIMSTONE_JSON = {
    "gameId": 118,
    "name": "Brimstone",
    "description": "Tears are replaced by a laser beam.",
    "quality": 4,
    "type": "passive",
    "rechargeTime": None,
    "imageUrl": "https://example.com/items.png",
    "sprite": {"x": 100, "y": 0, "width": 50, "height": 50},
    "introducedInVersion": "rebirth",
}


def build_items_app(
    repository: FakeItemRepository,
    *,
    scopes: frozenset[str] = frozenset({"api:access"}),
    rate_limiter: RateLimiter | None = None,
    verifier: FakeVerifier | None = None,
):
    app = create_app(build_settings())
    app.dependency_overrides[get_api_key_verifier] = lambda: (
        verifier or FakeVerifier(ApiPrincipal(user_id="user_1", scopes=scopes))
    )
    app.dependency_overrides[get_item_repository] = lambda: repository
    app.dependency_overrides[get_rate_limiter] = lambda: (
        rate_limiter or FakeRateLimiter()
    )
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    ["/v1/items", "/v1/items/random", "/v1/items/118", "/v1/meta"],
)
async def test_item_routes_without_api_key_return_401(path: str) -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(path)

    assert response.status_code == 401
    assert response.json() == {
        "error": {"code": "API_KEY_REQUIRED", "message": "API key required"}
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    ["/v1/items", "/v1/items/random", "/v1/items/118", "/v1/meta"],
)
async def test_item_routes_without_required_scope_return_403(path: str) -> None:
    app = build_items_app(
        FakeItemRepository([BRIMSTONE]),
        scopes=frozenset({"items:read"}),
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(path, headers={"X-API-Key": "ak_valid"})

    assert response.status_code == 403
    assert response.json() == {
        "error": {
            "code": "INSUFFICIENT_PERMISSIONS",
            "message": "Insufficient permissions",
        }
    }


@pytest.mark.asyncio
async def test_get_item_by_game_id_returns_camel_case_item() -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert response.json() == BRIMSTONE_JSON
    assert response.headers["ETag"].startswith('W/"')
    assert "s-maxage=30" in response.headers["Cache-Control"]
    assert "id" not in response.json()
    assert "createdAt" not in response.json()
    assert "updatedAt" not in response.json()


@pytest.mark.asyncio
async def test_get_item_returns_304_for_matching_if_none_match() -> None:
    limiter = FakeRateLimiter(
        RateLimitDecision(
            allowed=True,
            limit=100,
            remaining=99,
            reset_at=1_020,
            retry_after=None,
        )
    )
    verifier = FakeVerifier(
        ApiPrincipal(user_id="user_1", scopes=frozenset({"api:access"}))
    )
    app = build_items_app(
        FakeItemRepository([BRIMSTONE]),
        rate_limiter=limiter,
        verifier=verifier,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        first = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_valid"},
        )
        etag = first.headers["ETag"]
        response = await client.get(
            "/v1/items/118",
            headers={
                "X-API-Key": "ak_valid",
                "If-None-Match": f'"other,tag", {etag.removeprefix("W/")}',
            },
        )

    assert response.status_code == 304
    assert response.content == b""
    assert "content-length" not in response.headers
    assert response.headers["ETag"] == etag
    assert "s-maxage=30" in response.headers["Cache-Control"]
    assert response.headers["X-RateLimit-Remaining"] == "99"
    assert response.headers["X-Request-ID"]
    assert verifier.api_keys == ["ak_valid", "ak_valid"]


@pytest.mark.asyncio
async def test_get_item_does_not_return_304_for_nonmatching_if_none_match() -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={
                "X-API-Key": "ak_valid",
                "If-None-Match": 'W/"different"',
            },
        )

    assert response.status_code == 200
    assert response.json() == BRIMSTONE_JSON


@pytest.mark.asyncio
async def test_get_item_returns_304_for_wildcard_if_none_match() -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_valid", "If-None-Match": "*"},
        )

    assert response.status_code == 304
    assert response.content == b""


@pytest.mark.asyncio
async def test_get_missing_item_returns_404() -> None:
    app = build_items_app(FakeItemRepository())

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/9999",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "ITEM_NOT_FOUND",
            "message": "Item 9999 does not exist",
        }
    }


SAD_ONION = ItemRecord(
    game_id=1,
    name="The Sad Onion",
    description="Tears up.",
    quality=3,
    item_type="passive",
    recharge_time=None,
    image_url="https://example.com/1.png",
    introduced_in_version="rebirth",
)


@pytest.mark.asyncio
async def test_list_items_empty_returns_zero_total() -> None:
    app = build_items_app(FakeItemRepository())

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


@pytest.mark.asyncio
async def test_list_items_filters_by_quality_and_search() -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE, SAD_ONION]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        by_quality = await client.get(
            "/v1/items",
            params={"quality": 4},
            headers={"X-API-Key": "ak_valid"},
        )
        by_search = await client.get(
            "/v1/items",
            params={"search": "brim"},
            headers={"X-API-Key": "ak_valid"},
        )

    assert by_quality.status_code == 200
    assert by_quality.json()["total"] == 1
    assert by_quality.json()["items"] == [BRIMSTONE_JSON]
    assert by_search.status_code == 200
    assert by_search.json()["items"] == [BRIMSTONE_JSON]


@pytest.mark.asyncio
async def test_list_items_reflects_limit_and_offset() -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE, SAD_ONION]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items",
            params={"limit": 1, "offset": 1, "sort": "game_id"},
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 1
    assert body["offset"] == 1
    assert body["total"] == 2
    assert body["items"] == [BRIMSTONE_JSON]


@pytest.mark.asyncio
async def test_list_items_rejects_invalid_query() -> None:
    app = build_items_app(FakeItemRepository())

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        bad_quality = await client.get(
            "/v1/items",
            params={"quality": 9},
            headers={"X-API-Key": "ak_valid"},
        )
        bad_limit = await client.get(
            "/v1/items",
            params={"limit": 0},
            headers={"X-API-Key": "ak_valid"},
        )

    assert bad_quality.status_code == 422
    assert bad_quality.json()["error"]["code"] == "VALIDATION_ERROR"
    assert bad_limit.status_code == 422
    assert bad_limit.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"search": "x" * 101},
        {"type": "x" * 33},
        {"version": "x" * 65},
        {"offset": 10_001},
    ],
)
async def test_list_items_rejects_oversized_query_params(
    params: dict[str, str | int],
) -> None:
    repository = FakeItemRepository([BRIMSTONE])
    app = build_items_app(repository)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items",
            params=params,
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert repository.list_calls == 0
    assert repository.count_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("item_id", [0, -1])
async def test_item_id_must_be_positive(item_id: int) -> None:
    repository = FakeItemRepository([BRIMSTONE])
    app = build_items_app(repository)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            f"/v1/items/{item_id}",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert repository.get_calls == 0


@pytest.mark.asyncio
async def test_random_item_returns_item() -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/random",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert response.json() == BRIMSTONE_JSON


@pytest.mark.asyncio
async def test_random_item_without_match_returns_404() -> None:
    app = build_items_app(FakeItemRepository())

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/random",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "ITEM_NOT_FOUND",
            "message": "No item matches the given filters",
        }
    }


@pytest.mark.asyncio
async def test_rate_limit_headers_are_added_to_successful_response() -> None:
    limiter = FakeRateLimiter(
        RateLimitDecision(
            allowed=True,
            limit=100,
            remaining=99,
            reset_at=1_020,
            retry_after=None,
        )
    )
    app = build_items_app(
        FakeItemRepository([BRIMSTONE]),
        rate_limiter=limiter,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert response.headers["X-RateLimit-Limit"] == "100"
    assert response.headers["X-RateLimit-Remaining"] == "99"
    assert response.headers["X-RateLimit-Reset"] == "1020"
    assert "Retry-After" not in response.headers
    assert limiter.api_keys == ["ak_valid"]


@pytest.mark.asyncio
async def test_rate_limit_rejection_returns_429_and_quota_headers() -> None:
    limiter = FakeRateLimiter(
        RateLimitDecision(
            allowed=False,
            limit=100,
            remaining=0,
            reset_at=1_020,
            retry_after=20,
        )
    )
    repository = FakeItemRepository([BRIMSTONE])
    app = build_items_app(repository, rate_limiter=limiter)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 429
    assert response.json() == {
        "error": {
            "code": "RATE_LIMIT_EXCEEDED",
            "message": "Rate limit exceeded",
        }
    }
    assert response.headers["X-RateLimit-Limit"] == "100"
    assert response.headers["X-RateLimit-Remaining"] == "0"
    assert response.headers["X-RateLimit-Reset"] == "1020"
    assert response.headers["Retry-After"] == "20"
    assert repository.get_calls == 0


@pytest.mark.asyncio
async def test_missing_api_key_does_not_consume_rate_limit() -> None:
    limiter = FakeRateLimiter(
        RateLimitDecision(
            allowed=False,
            limit=100,
            remaining=0,
            reset_at=1_020,
            retry_after=20,
        )
    )
    app = build_items_app(FakeItemRepository([BRIMSTONE]), rate_limiter=limiter)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/v1/items/118")

    assert response.status_code == 401
    assert limiter.api_keys == []


@pytest.mark.asyncio
async def test_invalid_api_key_is_rate_limited_before_clerk_verification() -> None:
    limiter = FakeRateLimiter()
    verifier = FakeVerifier(
        ApiPrincipal(user_id="user_1", scopes=frozenset()),
        error=InvalidApiKeyError(),
    )
    app = build_items_app(
        FakeItemRepository([BRIMSTONE]),
        rate_limiter=limiter,
        verifier=verifier,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_invalid"},
        )

    assert response.status_code == 401
    assert limiter.api_keys == ["ak_invalid"]
    assert verifier.api_keys == ["ak_invalid"]


@pytest.mark.asyncio
async def test_rate_limit_rejection_prevents_clerk_verification() -> None:
    limiter = FakeRateLimiter(
        RateLimitDecision(
            allowed=False,
            limit=100,
            remaining=0,
            reset_at=1_020,
            retry_after=20,
        )
    )
    verifier = FakeVerifier(ApiPrincipal(user_id="user_1", scopes=frozenset()))
    app = build_items_app(
        FakeItemRepository([BRIMSTONE]),
        rate_limiter=limiter,
        verifier=verifier,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_invalid"},
        )

    assert response.status_code == 429
    assert limiter.api_keys == ["ak_invalid"]
    assert verifier.api_keys == []


@pytest.mark.asyncio
async def test_rate_limit_unavailability_returns_503_before_clerk() -> None:
    limiter = FakeRateLimiter(failure=RateLimitUnavailableError())
    verifier = FakeVerifier(ApiPrincipal(user_id="user_1", scopes=frozenset()))
    app = build_items_app(
        FakeItemRepository([BRIMSTONE]),
        rate_limiter=limiter,
        verifier=verifier,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "SERVICE_UNAVAILABLE",
            "message": "A required service is unavailable",
        }
    }
    assert verifier.api_keys == []


@pytest.mark.asyncio
async def test_rate_limiter_failure_keeps_valid_request_available() -> None:
    limiter = FakeRateLimiter()
    app = build_items_app(
        FakeItemRepository([BRIMSTONE]),
        rate_limiter=limiter,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/118",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert "X-RateLimit-Limit" not in response.headers


@pytest.mark.asyncio
async def test_meta_returns_api_version_and_item_count() -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE, SAD_ONION]))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/meta",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "apiVersion": "0.1.0",
        "datasetVersion": None,
        "gameVersion": None,
        "lastSync": None,
        "items": 2,
    }


@pytest.mark.asyncio
async def test_meta_returns_dataset_metadata_after_ingestion() -> None:
    metadata = DatasetMetadataRecord(
        dataset_version="platinum-god-2026-08-26",
        game_version="repentance",
        last_sync=datetime(2026, 8, 26, 10, 30, tzinfo=UTC),
    )
    app = build_items_app(FakeItemRepository([BRIMSTONE, SAD_ONION], metadata))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/meta",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "apiVersion": "0.1.0",
        "datasetVersion": "platinum-god-2026-08-26",
        "gameVersion": "repentance",
        "lastSync": "2026-08-26T10:30:00Z",
        "items": 2,
    }


@pytest.mark.asyncio
async def test_random_item_bypasses_cache() -> None:
    repository = FakeItemRepository([BRIMSTONE])
    app = build_items_app(repository)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/v1/items/random",
            headers={"X-API-Key": "ak_valid"},
        )

    assert response.status_code == 200
    assert response.json() == BRIMSTONE_JSON
    assert repository.random_calls == 1
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
async def test_health_remains_public() -> None:
    app = build_items_app(FakeItemRepository())

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_openapi_documents_item_routes() -> None:
    paths = create_app(build_settings()).openapi()["paths"]

    for path in (
        "/v1/items",
        "/v1/items/{item_id}",
        "/v1/items/random",
        "/v1/meta",
    ):
        assert paths[path]["get"]["security"] == [{"X-API-Key": []}]

    headers = paths["/v1/items/{item_id}"]["get"]["responses"]["429"]["headers"]
    assert set(headers) == {
        "Retry-After",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
    }
    responses = paths["/v1/items/{item_id}"]["get"]["responses"]
    assert set(responses["200"]["headers"]) >= {"ETag", "Cache-Control"}
    assert "304" in responses
    assert set(responses["304"]["headers"]) >= {"ETag", "Cache-Control"}
    assert "content" not in responses["304"]


@pytest.mark.parametrize("path", ["/v1/items", "/v1/items/118", "/v1/meta"])
async def test_edge_cache_is_partitioned_by_api_key(path: str) -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE]))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(path, headers={"X-API-Key": "ak_valid"})
        denied = await client.get(path)
    assert response.status_code == 200
    assert response.headers["Vary"] == "X-API-Key"
    assert "s-maxage=30" in response.headers["Cache-Control"]
    assert denied.status_code == 401
    assert denied.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "path", ["/v1/items", "/v1/items/random", "/v1/items/118", "/v1/meta"]
)
async def test_head_matches_get_and_requires_auth(path: str) -> None:
    app = build_items_app(FakeItemRepository([BRIMSTONE]))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        denied = await client.head(path)
        headers = {"X-API-Key": "ak_valid"}
        response = await client.head(path, headers=headers)
        get = await client.get(path, headers=headers)
    assert denied.status_code == 401
    assert response.status_code == get.status_code == 200
    assert response.content == denied.content == b""
    for name in ("Cache-Control", "Vary", "ETag", "X-RateLimit-Limit"):
        assert response.headers.get(name) == get.headers.get(name)
