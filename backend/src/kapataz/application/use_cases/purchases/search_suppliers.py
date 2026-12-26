"""Buscador de proveedores por nombre o NIF, para filtrar las compras (``docs/10`` §8)."""

from typing import Final

from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId

MAX_SUPPLIER_RESULTS: Final = 20


class SearchSuppliers:
    """Por una parte del nombre, sin acentos ni mayúsculas, o por el NIF completo."""

    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, text: str | None) -> tuple[Supplier, ...]:
        wanted = " ".join(text.split()) if text else ""
        if len(wanted) > MAX_PARTY_NAME_LENGTH:
            msg = f"La búsqueda tiene como mucho {MAX_PARTY_NAME_LENGTH} caracteres."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.suppliers.search(
                wanted or None,
                tax_id=SupplierTaxId.from_printed(wanted) if wanted else None,
                limit=MAX_SUPPLIER_RESULTS,
            )
