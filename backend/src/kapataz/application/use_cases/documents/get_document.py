"""Detalle de un documento para la pantalla de revisión (RF-IN-04 a RF-IN-06).

Lleva la extracción vigente con la confianza y la posición de cada campo, y
los motivos de revisión calculados ahora con las reglas del dominio (los que
se enseñan son los mismos que decidirán si se puede aprobar). Si el documento
está aprobado, también el cliente con el que se enlazó (RF-IN-08), o el
proveedor si es una compra (RF-CM-02).
"""

from dataclasses import dataclass

from kapataz.application.ports.purchases import PurchaseUnitOfWork, PurchaseUnitOfWorkFactory
from kapataz.application.use_cases.documents.common import DocumentNotFoundError, recheck
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import ReviewReason
from kapataz.domain.documents.source_document import DocumentStatus, SourceDocument
from kapataz.domain.purchases.supplier import Supplier


@dataclass(frozen=True, slots=True)
class DocumentView:
    document: SourceDocument
    review_reasons: tuple[ReviewReason, ...]
    customer: Customer | None = None
    supplier: Supplier | None = None


class GetDocument:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> DocumentView:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await uow.documents.get(document_id)
            if document is None:
                raise DocumentNotFoundError("El documento no existe.")
            # Mirado ahora: el otro puede haberse excluido o aprobado después, y
            # «Mis datos», haber cambiado.
            document = await recheck(uow, document)
            customer, supplier = None, None
            if document.status is DocumentStatus.APPROVED:
                if document.kind is not None and document.kind.is_supplier:
                    supplier = await _supplier(uow, document_id)
                else:
                    customer = await _customer(uow, document_id)
        return DocumentView(document, document.review_reasons, customer, supplier)


async def _customer(uow: PurchaseUnitOfWork, document_id: SourceDocumentId) -> Customer | None:
    historical = await uow.historical.get_for_document(document_id)
    return None if historical is None else await uow.customers.get(historical.customer_id)


async def _supplier(uow: PurchaseUnitOfWork, document_id: SourceDocumentId) -> Supplier | None:
    purchase = await uow.purchases.get_for_document(document_id)
    return None if purchase is None else await uow.suppliers.get(purchase.supplier_id)
