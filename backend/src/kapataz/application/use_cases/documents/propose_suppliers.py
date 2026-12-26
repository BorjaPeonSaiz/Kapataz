"""Proveedores con los que enlazar una compra al aprobarla (RF-CM-02).

Como ``propose_customers``, contra los proveedores de la cuenta y con el
emisor del documento, que es el proveedor. Un documento propio no propone
ninguno. Solo propone: no escribe nada.
"""

from dataclasses import dataclass

from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.use_cases.documents.common import DocumentNotFoundError
from kapataz.application.use_cases.documents.propose_customers import (
    MAX_CANDIDATES,
    MIN_NAME_SIMILARITY,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId


@dataclass(frozen=True, slots=True)
class SupplierProposal:
    """``same_tax_id``: el proveedor con el NIF del documento. ``similar``: por nombre, sin él."""

    same_tax_id: Supplier | None
    similar: tuple[Supplier, ...]


class ProposeSuppliers:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> SupplierProposal:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await uow.documents.get(document_id)
            if document is None:
                raise DocumentNotFoundError("El documento no existe.")
            if document.extraction is None or not document.extraction.kind.is_supplier:
                return SupplierProposal(None, ())
            printed = document.extraction.issuer
            number = printed.tax_id.value
            tax_id = None if number is None else SupplierTaxId.from_printed(number)
            same = None if tax_id is None else await uow.suppliers.get_by_tax_id(tax_id)
            name = printed.name.value
            similar = (
                ()
                if name is None
                else await uow.suppliers.find_similar_by_name(
                    name, min_similarity=MIN_NAME_SIMILARITY, limit=MAX_CANDIDATES + 1
                )
            )
        others = tuple(s for s in similar if same is None or s.id != same.id)
        return SupplierProposal(same, others[:MAX_CANDIDATES])
