# Plan AWS

1. Separar PostgreSQL de Redis en configuración, readiness e ingesta. Verificar con pytest.
2. Adaptar la API y las pruebas de caché y cuota. Validar con PostgreSQL 17 aislado.
3. Empaquetar API y lote en Docker. Inyectar parámetros al iniciar. Verificar arranque y fallos.
4. Aprovisionar por fases con CloudFormation, validar plantillas y documentar despliegue. Comprobar migraciones, snapshot y autenticación antes de cambiar tráfico.
