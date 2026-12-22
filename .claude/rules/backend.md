---
paths:
  - "backend/src/**/*.py"
---

# Backend

Origen: `.claude/agents/backend-fastapi.md`, que solo se carga si se lanza el agente.

- Las reglas de negocio no van en los routers ni en los repositorios.
- Un identificador de otra cuenta responde 404, nunca 403: no se revela que existe.
- Toda consulta sobre una tabla que crece tiene índice; justifícalo con EXPLAIN.
- Cada endpoint nuevo lleva prueba de contrato (schemathesis), prueba de error y prueba de acceso desde otra cuenta.
- Los esquemas de la API son propios: no se exponen entidades del dominio. Los errores, RFC 9457 con un tipo estable.
- Migraciones Alembic reversibles, con el downgrade probado.
