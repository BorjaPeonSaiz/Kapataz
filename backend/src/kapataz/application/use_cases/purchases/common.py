"""Lo común a las consultas de compras del agente."""

from kapataz.application.ports.purchases import PurchaseUnitOfWork
from kapataz.application.use_cases.documents.common import SupplierNotFoundError
from kapataz.domain.purchases.ids import SupplierId


async def require_supplier(uow: PurchaseUnitOfWork, supplier_id: SupplierId | None) -> None:
    """Un proveedor que no está en la cuenta, o que es de otra, no existe (RN-10)."""
    if supplier_id is not None and await uow.suppliers.get(supplier_id) is None:
        raise SupplierNotFoundError("El proveedor no existe.")
