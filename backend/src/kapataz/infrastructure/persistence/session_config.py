"""Ajustes de PostgreSQL de una transacción: la cuenta fijada y el tiempo máximo (R6-09).

``set_config(..., true)`` es ``SET LOCAL`` con parámetros: el valor vive solo
hasta el final de la transacción, así que una conexión reutilizada del pool no
arrastra la cuenta anterior. Las políticas RLS leen la cuenta con
``current_setting('app.tenant_id')`` (ADR-024).
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

_SET_TENANT = text("SELECT set_config('app.tenant_id', :tenant_id, true)")
_SET_TIMEOUT = text("SELECT set_config('statement_timeout', :timeout, true)")


async def set_tenant(connection: AsyncConnection | AsyncSession, tenant_id: UUID) -> None:
    """Fija la cuenta de la transacción: RLS filtra por ella."""
    await connection.execute(_SET_TENANT, {"tenant_id": str(tenant_id)})


async def set_statement_timeout(connection: AsyncConnection | AsyncSession, limit: str) -> None:
    """Tiempo máximo de cada sentencia de la transacción, como lo escribe PostgreSQL («2s»)."""
    await connection.execute(_SET_TIMEOUT, {"timeout": limit})
