"""Detalle de un documento para la pantalla de revisión (RF-IN-04 a RF-IN-06).

Lleva la extracción vigente con la confianza y la posición de cada campo, y
los motivos de revisión calculados ahora con las reglas del dominio (los que
se enseñan son los mismos que decidirán si se puede aprobar). Si el documento
está aprobado, también el cliente con el que se enlazó (RF-IN-08).
"""

from dataclasses import dataclass

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.documents.common import DocumentNotFoundError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import ReviewReason
from kapataz.domain.documents.source_document import DocumentStatus, SourceDocument


@dataclass(frozen=True, slots=True)
class DocumentView:
    document: SourceDocument
    review_reasons: tuple[ReviewReason, ...]
    customer: Customer | None


class GetDocument:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> DocumentView:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await uow.documents.get(document_id)
            if document is None:
                raise DocumentNotFoundError("El documento no existe.")
            customer = None
            if document.status is DocumentStatus.APPROVED:
                historical = await uow.historical.get_for_document(document_id)
                if historical is not None:
                    customer = await uow.customers.get(historical.customer_id)
        return DocumentView(document, document.review_reasons, customer)
