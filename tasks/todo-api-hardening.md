# Tasks: API hardening

- [ ] Añadir límites de `search`, `type`, `version`, `offset` e `item_id`.
- [ ] Devolver un resultado explícito de ingesta publicada/no-op.
- [ ] Invalidar Redis solo cuando se publica un dataset nuevo.
- [ ] Crear índice Alembic para `introduced_in_version`.
- [ ] Clasificar errores SQLAlchemy operativos frente a errores de programación.
- [ ] Implementar rate limiter Redis por API key: 100/60 s.
- [ ] Añadir respuestas 429, headers de cuota y `Retry-After`.
- [ ] Añadir tests unitarios, HTTP e integración aplicables.
- [ ] Documentar el comportamiento en README.
