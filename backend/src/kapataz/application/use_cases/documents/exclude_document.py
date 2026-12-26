"""Excluir un documento: deja de contar para todo (RN-08).

Si estaba aprobado, su histórico o su compra se borra en la misma transacción. La base de
datos lo exige al confirmar: un documento que no está aprobado no tiene
histórico ni compra (KZF08). Uno en revisión, fallido o descartado no tiene histórico,
así que excluirlo no lo toca. Excluir no borra el PDF ni sus extracciones: se
puede reabrir. Excluir cambia los datos de la cuenta: hace falta la
suscripción activa (RN-12).
"""

from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    document_for_update,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import DocumentStatus, SourceDocument


class ExcludeDocument:
    def __init__(
        self, uow_factory: PurchaseUnitOfWorkFactory, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> SourceDocument:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await document_for_update(uow, document_id)
            excluded = document.exclude()
            if document.status is DocumentStatus.APPROVED:
                if document.kind is not None and document.kind.is_supplier:
                    await uow.purchases.delete_for_document(document_id)
                else:
                    await uow.historical.delete_for_document(document_id)
            await uow.documents.save(excluded)
            await uow.commit()
        return excluded
