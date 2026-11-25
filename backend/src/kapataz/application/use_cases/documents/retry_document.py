"""Reintentar a mano un documento fallido (RF-IN-01, ADR-026).

El dominio decide si el motivo se puede reintentar: un PDF cifrado, ilegible
o enorme seguirá igual. El documento vuelve a ``uploaded`` y su ingesta se
encola en la misma transacción. Reintentar usa la IA: hace falta la
suscripción activa (RN-12).
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    document_for_update,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument


class RetryDocument:
    def __init__(self, uow_factory: UnitOfWorkFactory, subscriptions: SubscriptionPort) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> SourceDocument:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            retried = (await document_for_update(uow, document_id)).retry()
            await uow.documents.save(retried)
            await uow.ingestion_queue.enqueue(tenant_id, document_id)
            await uow.commit()
        return retried
