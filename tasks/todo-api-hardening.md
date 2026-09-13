# Tasks: API hardening

- [x] Añadir límites de `search`, `type`, `version`, `offset` e `item_id`.
- [x] Devolver un resultado explícito de ingesta publicada/no-op.
- [x] Invalidar Redis solo cuando se publica un dataset nuevo.
- [x] Crear índice Alembic para `introduced_in_version`.
- [x] Clasificar errores SQLAlchemy operativos frente a errores de programación.
- [x] Implementar rate limiter Redis por API key: 100/60 s.
- [x] Añadir respuestas 429, headers de cuota y `Retry-After`.
- [x] Añadir tests unitarios, HTTP e integración aplicables.
- [x] Documentar el comportamiento en README.
