# Spec: Endurecimiento de la API de items

## Objective

Endurecer las rutas autenticadas de lectura sin introducir nuevas dependencias ni
cambiar los campos actuales de las respuestas. La API debe rechazar entradas
excesivas antes de llegar a PostgreSQL, limitar el consumo por API key, mantener
la coherencia del cache tras ingestas no-op y distinguir una indisponibilidad de
base de datos de un error de programación.

## Contract decisions

- `search` admite como máximo 100 caracteres.
- `type` admite como máximo 32 caracteres.
- `version` admite como máximo 64 caracteres.
- `offset` queda limitado a `10_000`; `limit` conserva su rango `1..100`.
- `{item_id}` debe ser un entero positivo; los valores no válidos responden 422.
- El rate limit es global por API key, usa una ventana fija de 60 segundos y
  permite 100 solicitudes autenticadas por ventana.
- La API usa un SHA-256 de la API key como parte de la clave Redis; nunca guarda
  ni registra la clave original.
- Las respuestas permitidas incluyen `X-RateLimit-Limit`,
  `X-RateLimit-Remaining` y `X-RateLimit-Reset`. Una respuesta 429 añade
  `Retry-After` en segundos.
- Un fallo operativo de Redis en el rate limiter permite continuar (*fail-open*)
  y se registra con campos estructurados. En ese caso no se inventan headers de
  cuota.
- El rate limiter se ejecuta después de autenticar y comprobar `api:access`.
- Solo errores de conexión, timeout o desconexión de SQLAlchemy se convierten en
  `503 SERVICE_UNAVAILABLE`; errores de consulta/programación se propagan al
  handler genérico `500 INTERNAL_ERROR`.
- Una ingesta que detecta un snapshot antiguo devuelve `None` y no incrementa la
  generación de Redis; una ingesta publicada devuelve su timestamp.
- `introduced_in_version` recibe un índice mediante una migración Alembic
  reversible.

## Commands

```bash
uv run pytest
uv run pytest tests/test_items_api.py tests/test_rate_limit.py
uv run ruff check .
uv run ruff format --check .
uv run pyright
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/isaac_api_test make integration
```

## Project Structure

```text
app/auth/rate_limit.py                  # Lógica y contrato del rate limiter
app/auth/dependencies.py                # Dependencias de API key existentes
app/items/schemas.py                    # Límites de filtros y paginación
app/items/router.py                     # Dependencias y documentación 429
app/items/repository.py                 # Mapeo preciso de errores DB
app/ingestion/service.py                # Resultado publicado/no-op
scripts/ingest.py                       # Invalidación condicional
alembic/versions/*_add_item_version...  # Índice de versión
tests/test_rate_limit.py
tests/test_items_api.py
tests/test_ingestion_service.py
tests/test_ingest_cli.py
```

## Code Style

Los límites se expresan en los schemas Pydantic y el rate limiter encapsula el
hash, la ventana y la decisión de cuota. Las rutas solo conectan dependencias y
respuestas HTTP:

```python
@router.get(
    "",
    response_model=ItemListResponse,
    responses={**LIST_RESPONSES, 429: {"model": ErrorResponse}},
)
async def list_items(...):
    return await service.list_items(params)
```

No se añaden dependencias externas, middleware global ni almacenamiento de API
keys en claro.

## Testing Strategy

- Tests unitarios deterministas del rate limiter con un reloj y Redis falsos:
  100 solicitudes permitidas, la 101 devuelve 429, aislamiento por key,
  cálculo de `Retry-After` y fallback cuando Redis falla.
- Tests HTTP verifican los headers de cuota en respuestas 200 y 429, el envelope
  de error y que las rutas sin API key siguen respondiendo 401.
- Tests HTTP verifican límites de strings, `offset` y `item_id` positivo.
- Tests del servicio y CLI verifican que un no-op devuelve `None`, no invalida
  Redis y que una ingesta real sí lo hace.
- Tests de repository verifican que errores de disponibilidad producen 503 y un
  `SQLAlchemyError` no operativo no se convierte en 503.
- La migración se valida en la suite de integración PostgreSQL opt-in.

## Boundaries

### Always

- Validar los límites en el borde HTTP.
- Mantener el formato `{error: {code, message}}`.
- No registrar ni persistir API keys.
- Usar Alembic para el índice.
- Mantener Redis fail-open solo para el rate limiter, no para autenticación.
- Añadir una prueba por cada comportamiento nuevo o corregido.

### Ask first

- Cambiar los valores de cuota o hacerla configurable por plan.
- Cambiar fail-open por fail-closed.
- Sustituir la ventana fija por sliding window/token bucket.
- Cambiar la semántica pública de paginación o los nombres de headers.

### Never

- Aceptar una API key sin verificarla por una caída de Clerk.
- Devolver detalles internos de SQLAlchemy.
- Usar la API key original como clave Redis o en logs.
- Editar una migración ya aplicada.
- Invalidar cache cuando no se publicó un dataset nuevo.

## Success Criteria

- Entradas fuera de los límites responden 422 sin consultar el repository.
- `GET /v1/items/{item_id}` rechaza IDs cero o negativos con 422.
- Las primeras 100 solicitudes autenticadas de una ventana pasan y la 101
  responde 429 con `Retry-After` y headers `X-RateLimit-*`.
- Un fallo de Redis en el rate limiter no bloquea una solicitud válida.
- Un no-op de ingesta devuelve `None` y no cambia la generación Redis.
- El filtro por versión tiene un índice gestionado por Alembic.
- Solo errores DB operativos responden 503; errores SQLAlchemy no operativos
  llegan a 500 genérico.
- `pytest`, Ruff, formato, Pyright e integración PostgreSQL pasan.

## Open Questions

Ninguna: los valores y la política inicial se fijan arriba para esta slice.
