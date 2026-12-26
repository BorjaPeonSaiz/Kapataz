"""Rescatar un documento descartado indicando qué es (RF-IN-02).

El clasificador lo dio por «otro» y el usuario dice que es un documento suyo o
de un proveedor. El mismo PDF no se puede volver a subir (RF-IN-07), así que se
rescata: vuelve a ``read`` con su clase fijada y su ingesta se encola en la
misma transacción; el worker lo extrae como esa clase sin volver a
clasificarlo. Extraer usa la IA: hace falta la suscripción activa (RN-12).
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    document_for_update,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument


class ReclassifyDocument:
    def __init__(self, uow_factory: UnitOfWorkFactory, subscriptions: SubscriptionPort) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(
        self, tenant_id: TenantId, document_id: SourceDocumentId, kind: DocumentKind
    ) -> SourceDocument:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            rescued = (await document_for_update(uow, document_id)).reclassify(kind)
            await uow.documents.save(rescued)
            await uow.ingestion_queue.enqueue(tenant_id, document_id)
            await uow.commit()
        return rescued
