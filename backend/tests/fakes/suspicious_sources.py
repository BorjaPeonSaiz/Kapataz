"""Documentos sospechosos en memoria: gemelo de ``SqlSuspiciousSources`` (ADR-008).

Separa las cuentas como RLS. ``documents`` son los documentos sospechosos de
cada cuenta y ``customers``, los clientes que aparecen en alguno de ellos.
Guarda cada consulta para que las pruebas vean qué se preguntó.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from uuid import UUID

from kapataz.domain.accounts.model import TenantId


@dataclass
class InMemorySuspiciousSources:
    documents: dict[TenantId, set[UUID]] = field(default_factory=dict)
    customers: dict[TenantId, set[UUID]] = field(default_factory=dict)
    queries: list[tuple[TenantId, frozenset[UUID], frozenset[UUID]]] = field(default_factory=list)

    def mark_document(self, tenant_id: TenantId, document_id: UUID) -> None:
        self.documents.setdefault(tenant_id, set()).add(document_id)

    def mark_customer(self, tenant_id: TenantId, customer_id: UUID) -> None:
        self.customers.setdefault(tenant_id, set()).add(customer_id)

    async def any_suspicious(
        self,
        tenant_id: TenantId,
        *,
        documents: Collection[UUID],
        customers: Collection[UUID],
    ) -> bool:
        self.queries.append((tenant_id, frozenset(documents), frozenset(customers)))
        return bool(
            self.documents.get(tenant_id, set()) & set(documents)
            or self.customers.get(tenant_id, set()) & set(customers)
        )
