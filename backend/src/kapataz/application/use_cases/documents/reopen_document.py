"""Reabrir un documento excluido: vuelve a donde estaba (RF-IN-06).

Con extracción, a revisión con las reglas actuales. Así se corrige un
histórico ya aprobado: excluir, reabrir, corregir y volver a aprobar, que crea
otro histórico. Ninguno se modifica (RF-IN-09). Un fallido o un descartado
excluidos vuelven a ``failed`` o a ``discarded`` con su motivo; la cola no se
toca: reintentar o rescatar es otro paso del usuario. Reabrir cambia los datos
de la cuenta: hace falta la suscripción activa (RN-12).
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    check_duplicate,
    document_for_update,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument


class ReopenDocument:
    def __init__(self, uow_factory: UnitOfWorkFactory, subscriptions: SubscriptionPort) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> SourceDocument:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            reopened = (await document_for_update(uow, document_id)).reopen()
            reopened = await check_duplicate(uow, reopened)
            await uow.documents.save(reopened)
            await uow.commit()
        return reopened
