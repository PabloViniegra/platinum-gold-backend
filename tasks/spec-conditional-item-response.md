# Spec: Conditional item responses

## Objective

Reduce repeated payload transfer for the stable item resource without allowing
shared caches to expose authenticated data.

## Contract

- `GET /v1/items/{item_id}` returns an ETag derived from the response content.
- A matching `If-None-Match` (including weak comparison, lists, and `*`) returns
  304 with an empty body.
- Responses advertise `Cache-Control: private, no-cache`; they are not publicly
  cacheable.
- Authentication, rate-limit headers, error envelopes, and the item JSON shape
  remain unchanged.
- OpenAPI documents the ETag/cache headers and 304 response.

## Commands

```bash
uv run pytest tests/test_items_api.py
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

## Project Structure

- `app/items/router.py`: conditional response behavior and OpenAPI metadata.
- `tests/test_items_api.py`: HTTP contract tests.
- `README.md`: API behavior documentation.

## Code Style

Keep conditional HTTP behavior in the route layer; let `ItemService` continue to
return the existing `ItemResponse` model.

## Testing Strategy

Use HTTPX `ASGITransport`. Verify first response, matching and non-matching
validators, weak/list/wildcard matching, empty 304 body, and preserved request and
rate-limit headers.

## Boundaries

- Always: preserve the current authenticated API contract and avoid public cache
  directives.
- Ask first: add validators to list/random/meta routes or change authentication.
- Never: expose the item representation to shared caches.

## Success Criteria

- A normal item GET returns JSON, ETag, and private revalidation policy.
- A matching conditional GET returns 304, no body, and the same ETag.
- A non-matching conditional GET remains 200.
- OpenAPI represents 304 without an error payload.

## Open Questions

None.
