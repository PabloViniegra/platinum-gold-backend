<div align="center">

<img src="https://img.shields.io/badge/THE%20BINDING%20OF%20ISAAC-API-2A0A14?style=for-the-badge&labelColor=1A0610&color=8B0000&logo=fastapi&logoColor=FFFFFF" alt="The Binding of Isaac API" />

<br />

<img src="https://upload.wikimedia.org/wikipedia/en/thumb/e/e1/The_Binding_of_Issac_Rebirth_cover.jpg/250px-The_Binding_of_Issac_Rebirth_cover.jpg" alt="The Binding of Isaac cover art" width="250" />

<br />

<p><strong>A typed, authenticated read API for the catalog dataset of The Binding of Isaac.</strong></p>

<p>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=FFFFFF" alt="Python 3.13" /></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-0.141-009688?style=flat-square&logo=fastapi&logoColor=FFFFFF" alt="FastAPI" /></a>
  <a href="https://www.postgresql.org/"><img src="https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square&logo=postgresql&logoColor=FFFFFF" alt="PostgreSQL 17" /></a>

  <a href="https://clerk.com/"><img src="https://img.shields.io/badge/Auth-Clerk-6C47FF?style=flat-square&logo=clerk&logoColor=FFFFFF" alt="Clerk auth" /></a>
  <a href="https://docs.astral.sh/uv/"><img src="https://img.shields.io/badge/uv-managed-DE5FE9?style=flat-square&logo=uv&logoColor=FFFFFF" alt="uv" /></a>
  <a href="https://www.docker.com/"><img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=FFFFFF" alt="Docker Compose" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22C55E?style=flat-square" alt="MIT License" /></a>
</p>

</div>

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Local Setup](#local-setup)
- [Offline Ingestion](#offline-ingestion)
- [API](#api)
- [Health Checks](#health-checks)
- [Cache Behavior](#cache-behavior)
- [Quality Gates](#quality-gates)
- [Configuration](#configuration)
- [Project Layout](#project-layout)
- [License](#license)
- [Acknowledgements](#acknowledgements)

## Overview

FastAPI serves the catalog from PostgreSQL. Clerk verifies API keys on origin
requests. CloudFront caches catalog responses for 30 seconds per key and query.
See the [AWS deployment guide](infra/README.md) for the infrastructure, scheduled
ingestion, deployment checks and rollback.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture/stack-dark.png" />
  <img src="docs/architecture/stack.png" alt="Architecture diagram: Astro on Vercel calls CloudFront, which signs requests to the FastAPI Lambda in private subnets; the API reads PostgreSQL on RDS, verifies API keys with Clerk and reads secrets from SSM. EventBridge Scheduler runs a daily ingestion Lambda that loads the S3 snapshot into RDS. GitHub Actions pushes images to ECR and deploys." />
</picture>

| Concern | Choice | Notes |
|---|---|---|
| Language | Python 3.13 | Strict type checking with Pyright |
| Web framework | FastAPI | Async, OpenAPI 3.1 |
| Database | PostgreSQL 17 | Async SQLAlchemy 2.0 with `asyncpg` |
| Migrations | Alembic | Authoritative schema changes |
| Cache | CloudFront | Per API key and full query string |
| Auth | Clerk Backend API | API-key bearer, fail-closed |
| Settings | Pydantic Settings | Strict URL validation |
| Packaging | `uv` | Locked workspace with dev group |
| Local infra | Docker Compose | PostgreSQL only |

## Requirements

- Python 3.13
- [uv](https://docs.astral.sh/uv/)
- Docker with Compose

## Local Setup

```bash
uv sync --all-groups
cp .env.example .env
docker compose up -d postgres
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

The interactive API documentation is available at
`http://127.0.0.1:8000/docs`.

A Makefile shortcut wraps the same flow:

```bash
make setup     # locked dependency install
make up        # start PostgreSQL
make migrate   # apply pending migrations
make dev       # run the development server
```

## Offline Ingestion

Platinum God is the upstream source. Ingestion runs offline from an explicit,
versioned JSON snapshot and never scrapes or contacts the upstream source from
the API runtime.

After configuring `DATABASE_URL` in `.env`, publish an explicit
snapshot with:

```bash
make ingest SNAPSHOT=/path/to/items.json
```

Platinum God item images are shared spritesheets, so each item needs `sprite`
coordinates. Save the Platinum God page and its `assets/main.css`, then add
them to a snapshot before publishing:

```bash
uv run python -m scripts.add_sprites --html page.html --css main.css \
  --input items.json --output items.with-sprites.json
```

The command lists items without a sprite; they keep `sprite: null`.

AWS Scheduler also runs the batch against the private S3 snapshot.
Production reserves `datasetVersion` equal to `example` (case-insensitive) for local fixtures. Both deployment and ingestion reject that version.

The command validates the complete snapshot before opening a transaction,
upserts items by `gameId`, preserves records absent from the snapshot, and
updates dataset metadata only after the full transaction succeeds. Concurrent
runs take an advisory lock. Older runs cannot overwrite a more recent sync.
Invalid input and database failures exit non-zero without partial publication.

The snapshot contract and update policy are documented in
`tasks/spec-initial-ingestion.md`.

## API

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | None | Liveness probe |
| `GET` | `/health/ready` | None | Readiness probe (PostgreSQL) |
| `GET` | `/v1/items` | `X-API-Key` | Paginated item list |
| `GET` | `/v1/items/{item_id}` | `X-API-Key` | Item by stable identifier |
| `GET` | `/v1/items/random` | `X-API-Key` | Single random item, never cached |
| `GET` | `/v1/meta` | `X-API-Key` | Dataset metadata |

All listed routes also support `HEAD` with the same authorization and cache policy as `GET`, returning headers only.

Authenticated routes expect a Clerk-issued API key in the `X-API-Key` header.
The verifier is bound at startup and fails closed when `CLERK_SECRET_KEY` is
absent. Production settings require a non-empty secret; development and test
settings may omit it, but protected requests still fail closed.

Each origin response includes an `X-Request-ID`. A CloudFront hit reuses the
origin response headers, including the request ID and remaining quota.

Authenticated data routes also include `X-RateLimit-Limit`,
`X-RateLimit-Remaining`, and `X-RateLimit-Reset` headers. The fixed-window limit
is 100 origin requests per supplied API key every 60 seconds and runs before Clerk
verification. Requests without a key do not consume quota. When the limit is
exceeded, the API returns `429` with `Retry-After` and the standard error
envelope. If PostgreSQL is temporarily unavailable, production returns
`503 SERVICE_UNAVAILABLE`; development and test proceed without quota headers
and log the failure. Authentication remains fail-closed in every environment.

The origin returns a weak `ETag` on item detail responses. A matching
`If-None-Match` returns `304 Not Modified` with an empty body.

## Health Checks

`GET /health` is a liveness check and does not contact infrastructure.

```json
{"status":"ok"}
```

`GET /health/ready` returns 200 when PostgreSQL is available and 503 otherwise.

## Cache Behavior

Only successful item, list and metadata responses opt into the shared cache.
CloudFront includes `X-API-Key` and every query parameter in the cache key.
Random results, errors and health probes use `no-store`. Hits bypass Clerk and
the PostgreSQL quota. Changes to keys, scopes or catalog data may take up to
30 seconds to become visible. Quota counters are transient and may reset on
a database crash.

## Quality Gates

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

Apply and roll back migrations with:

```bash
uv run alembic upgrade head
uv run alembic downgrade -1
```

Pull requests and pushes to `main` run the quality gates and the PostgreSQL
integration job from `.github/workflows/ci.yml`.

Run PostgreSQL integration tests against an explicit database with:

```bash
docker compose exec -T postgres psql -U postgres -d postgres -c 'CREATE DATABASE isaac_api_test;'
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/isaac_api_test make integration
```

The integration target only accepts local PostgreSQL databases whose name
ends in `_test`, and applies migrations before running. Integration tests are
opt-in so the regular test suite does not require Docker or a live database.

Production schema changes must use Alembic. The application never creates
tables automatically at startup.

## Configuration

| Variable | Required | Purpose |
|---|---:|---|
| `DATABASE_URL` | Yes | Async SQLAlchemy URL using `postgresql+asyncpg` |

| `DEPENDENCY_TIMEOUT_SECONDS` | No | PostgreSQL timeout, defaults to `2` |

| `CLERK_SECRET_KEY` | Production | Clerk Backend secret for protected routes. Development/test may omit it; missing values fail closed at request time. |
| `ENVIRONMENT` | No | `development`, `test`, or `production` |
| `LOG_LEVEL` | No | Python log level, defaults to `INFO` |

Non-loopback PostgreSQL connections use verified TLS in every environment.
Local loopback and Unix-socket connections may remain unencrypted.

The ingestion command requires an explicit database hostname or the approved
local socket directories (`/run/postgresql` or `/var/run/postgresql`), plus
the database name and remote credentials in `DATABASE_URL`; it rejects driver
environment overrides, ambient trust stores, key logging, and routing or TLS
query parameters. The asyncpg `prepared_statement_cache_size` option remains
supported from `0` through `1000`.

Do not embed API keys intended for server-to-server use in public browser
JavaScript.

## Project Layout

```text
app/
|-- core/       # Configuration and runtime infrastructure
|-- health/     # Liveness and readiness feature
|-- ingestion/  # Offline snapshot validation and persistence
|-- items/      # Item model and authenticated read API
|-- auth/       # Clerk API-key verifier binding
|-- meta/       # Dataset metadata model
`-- main.py     # FastAPI application factory and lifespan
alembic/        # Database migrations
data/           # Non-authoritative local example snapshots
scripts/        # Offline administrative commands
tests/          # Unit, API, and opt-in integration tests
tasks/          # Approved specifications and implementation plans
```

## License

Released under the [MIT License](LICENSE).

## Acknowledgements

- Upstream dataset: [Platinum God](https://platinumgod.com/)
- Game and artwork: The Binding of Isaac, by Edmund McMillen and Florian Himsl
  (published by Nicalis). All game-related trademarks and imagery are the
  property of their respective owners. This project is a community-driven
  data layer and is not affiliated with or endorsed by the rights holders.

<!-- graphify:start -->
## Graphify — AI Knowledge Graph

This project uses [Graphify](https://github.com/safishamsi/graphify) to generate a
queryable knowledge graph of the source code. AI coding assistants read the graph
instead of broad file searches, which reduces unnecessary reads and improves accuracy.

The graph is built locally in `graphify-out/` (git-ignored) and regenerates automatically
after each commit.

### Setup (once per machine)

Requires Python 3.12+.

```bash
pip install graphifyy
python -m graphify .
```

> **Windows note:** always use `python -m graphify`, never `graphify` directly — the
> executable may not be on PATH.

### Manual update

```bash
python -m graphify . --update
```

### Query the graph from your assistant

```
python -m graphify query "where is the projects store?"
python -m graphify path "ModuleA" "ModuleB"
python -m graphify explain "concept-name"
```
<!-- graphify:end -->
