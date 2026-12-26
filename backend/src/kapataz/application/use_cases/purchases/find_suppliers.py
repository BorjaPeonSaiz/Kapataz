"""``buscar_proveedores(texto)``: proveedores cuyo nombre se parece al texto (RF-CM-03).

El paso previo a toda consulta de un proveedor, como ``buscar_clientes``: con
más de un candidato, el agente pregunta cuál es (RF-CO-05); sin ninguno, lo
dice (RF-CO-06). El buscador de la pantalla de compras es ``SearchSuppliers``.
"""

from typing import Final

from kapataz.application.ports.billing_queries import MAX_SEARCH_TEXT_LENGTH
from kapataz.application.ports.purchase_queries import SupplierMatch
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId

MAX_SUPPLIER_MATCHES: Final = 5


class FindSuppliers:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, text: str) -> tuple[SupplierMatch, ...]:
        """Del más parecido al menos, como mucho ``MAX_SUPPLIER_MATCHES``."""
        wanted = " ".join(text.split())
        if not 1 <= len(wanted) <= MAX_SEARCH_TEXT_LENGTH:
            msg = f"El texto del proveedor tiene de 1 a {MAX_SEARCH_TEXT_LENGTH} caracteres."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.purchase_queries.search_suppliers(wanted, limit=MAX_SUPPLIER_MATCHES)
