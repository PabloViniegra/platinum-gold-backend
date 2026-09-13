# Implementation Plan: API hardening

## Overview

Implementar validación de entradas, rate limiting por API key, invalidación de
cache condicional, un índice de búsqueda por versión y un mapeo correcto de
errores de base de datos. Las respuestas existentes permanecen compatibles salvo
los nuevos 422 y 429 definidos en `tasks/spec-api-hardening.md`.

## Architecture Decisions

- El rate limiter será una dependencia de las rutas protegidas, después de
  `require_scopes("api:access")`, para no contar peticiones no autenticadas.
- Redis usará una clave con hash SHA-256 de la API key y una ventana UTC fija; un
  script Lua hará incremento y expiración de forma atómica.
- Los headers de cuota se escribirán en la respuesta FastAPI; `AppError` aceptará
  headers opcionales para conservarlos también en 429.
- Los errores SQLAlchemy se clasificarán por disponibilidad; no se añadirá una
  capa genérica de repository.
- El índice se añadirá con una nueva migración, sin editar revisiones existentes.

## Task List

### Phase 1: Input and persistence safety

- [x] Task 1: Añadir límites a filtros, `offset` e `item_id` con tests HTTP.
- [x] Task 2: Señalizar no-op con `None` y corregir la invalidación.
- [x] Task 3: Añadir el índice reversible de `introduced_in_version`.
- [x] Task 4: Separar errores DB operativos de errores SQLAlchemy no operativos.

### Checkpoint: Safety

- [x] Tests de schemas, API, ingesta y repository pasan.
- [x] La migración tiene `upgrade` y `downgrade`.

### Phase 2: Rate limiting

- [x] Task 5: Implementar el rate limiter determinista con Redis y fail-open.
- [x] Task 6: Conectarlo a rutas protegidas, errors y OpenAPI con tests HTTP.

### Checkpoint: Rate limit

- [x] 100 solicitudes pasan, la 101 responde 429.
- [x] Los headers de cuota y `Retry-After` se conservan en 200 y 429.
- [x] Redis caído no bloquea el acceso válido.

### Phase 3: Complete verification

- [x] Actualizar README con el rate limit.
- [x] Ejecutar pytest, Ruff, formato y Pyright.
- [ ] Ejecutar integración PostgreSQL si hay una base `_test` disponible.

La integración PostgreSQL no se ejecutó porque no había ningún servicio
disponible (`docker compose ps` no mostró contenedores).

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| La ventana de rate limit no expira tras un fallo entre comandos | Alto | Incremento y expiración en un único script Lua |
| Redis no disponible bloquea la API | Medio | Política fail-open solo para el limitador |
| Headers de cuota se pierden en 429 | Medio | Pasarlos explícitamente mediante `AppError.headers` |
| Errores SQLAlchemy de programación se ocultan como 503 | Medio | Clasificar `OperationalError`, `InterfaceError`, desconexiones y timeouts |
| Índice bloquea escrituras en una tabla grande | Bajo | Revisar tamaño; usar creación concurrente si producción lo requiere |

## Verification

Cada task seguirá RED, GREEN, REFACTOR y dejará la suite enfocada en verde antes
de continuar. Al final se ejecutarán todos los quality gates documentados en el
README.

## Open Questions

Ninguna.
