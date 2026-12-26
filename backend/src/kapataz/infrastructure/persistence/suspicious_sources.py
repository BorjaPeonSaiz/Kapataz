"""Si un dato de una consulta del agente viene de un documento sospechoso, en PostgreSQL (S6-06).

Implementa ``SuspiciousSourcesPort``. Una transacción corta de solo lectura
con la cuenta fijada (``set_config('app.tenant_id')``, ADR-024): RLS filtra
cada fila, y la consulta filtra además por ``tenant_id`` (RN-10). El criterio
de «sospechoso» es el de la búsqueda (S5-07): ``suspicious_content`` no vacío.

No lee ni devuelve contenido: solo si existe alguna fila.

Acotada como las consultas de la facturación (S6-R-06, el patrón de S6-14):
la transacción es ``READ ONLY`` y fija ``statement_timeout``
(``STATEMENT_TIMEOUT``, con ``set_config(..., true)``, que es ``SET LOCAL``).
Si el tiempo se agota o falla cualquier otra cosa, el error sube y la
herramienta falla: su resultado no llega al modelo sin saber si es
sospechoso (fallo cerrado, ``SuspicionMarkingExecutor``).

El histórico se lee con SQL de texto de solo lectura, como el índice de
búsqueda: las tablas ``Historical*Row`` solo las usan su repositorio y
``billing_queries.py`` (guarda de ADR-017 en
``tests/unit/application/test_historico_solo_lectura.py``).
"""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import ColumnElement, bindparam, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.persistence.bounded_queries import STATEMENT_TIMEOUT
from kapataz.infrastructure.persistence.session_config import set_statement_timeout, set_tenant
from kapataz.infrastructure.persistence.tables import SourceDocumentRow

# Primera sentencia de la transacción: después ya no se puede cambiar.
_READ_ONLY = text("SET TRANSACTION READ ONLY")
# Algún histórico de esos clientes viene de un documento sospechoso.
_SUSPICIOUS_CUSTOMER = text(
    "SELECT EXISTS ("
    "SELECT 1 FROM historical_invoices h JOIN source_documents d "
    "ON d.tenant_id = h.tenant_id AND d.id = h.source_document_id "
    "WHERE h.tenant_id = :tenant_id AND h.customer_id IN :customers "
    "AND coalesce(jsonb_array_length(d.suspicious_content), 0) > 0"
    ") OR EXISTS ("
    "SELECT 1 FROM historical_quotes h JOIN source_documents d "
    "ON d.tenant_id = h.tenant_id AND d.id = h.source_document_id "
    "WHERE h.tenant_id = :tenant_id AND h.customer_id IN :customers "
    "AND coalesce(jsonb_array_length(d.suspicious_content), 0) > 0"
    ")"
).bindparams(bindparam("customers", expanding=True))

# Alguna compra de esos proveedores viene de un documento sospechoso.
_SUSPICIOUS_SUPPLIER = text(
    "SELECT EXISTS ("
    "SELECT 1 FROM purchase_documents p JOIN source_documents d "
    "ON d.tenant_id = p.tenant_id AND d.id = p.source_document_id "
    "WHERE p.tenant_id = :tenant_id AND p.supplier_id IN :suppliers "
    "AND coalesce(jsonb_array_length(d.suspicious_content), 0) > 0"
    ")"
).bindparams(bindparam("suppliers", expanding=True))


def _suspicious() -> ColumnElement[bool]:
    return func.coalesce(func.jsonb_array_length(SourceDocumentRow.suspicious_content), 0) > 0


class SqlSuspiciousSources:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def any_suspicious(
        self,
        tenant_id: TenantId,
        *,
        documents: Collection[UUID],
        customers: Collection[UUID],
        suppliers: Collection[UUID] = (),
    ) -> bool:
        if not documents and not customers and not suppliers:
            return False
        async with self._engine.connect() as conn, conn.begin():
            await conn.execute(_READ_ONLY)
            await set_statement_timeout(conn, STATEMENT_TIMEOUT)
            await set_tenant(conn, tenant_id)
            if documents:
                found = await conn.scalar(
                    select(
                        exists().where(
                            SourceDocumentRow.tenant_id == tenant_id,
                            SourceDocumentRow.id.in_(sorted(documents)),
                            _suspicious(),
                        )
                    )
                )
                if found:
                    return True
            if customers:
                found = await conn.scalar(
                    _SUSPICIOUS_CUSTOMER,
                    {"tenant_id": tenant_id, "customers": sorted(customers)},
                )
                if found:
                    return True
            if suppliers:
                found = await conn.scalar(
                    _SUSPICIOUS_SUPPLIER,
                    {"tenant_id": tenant_id, "suppliers": sorted(suppliers)},
                )
                return bool(found)
        return False
