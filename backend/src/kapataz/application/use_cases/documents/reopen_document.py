"""Reabrir un documento excluido: vuelve a donde estaba (RF-IN-06).

Con extracción, a revisión con las reglas actuales. Así se corrige un
histórico ya aprobado: excluir, reabrir, corregir y volver a aprobar, que crea
otro histórico. Ninguno se modifica (RF-IN-09). Un fallido o un descartado
excluidos vuelven a ``failed`` o a ``discarded`` con su motivo; la cola no se
toca: reintentar o rescatar es otro paso del usuario.
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.documents.common import document_for_update
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument


class ReopenDocument:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> SourceDocument:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            reopened = (await document_for_update(uow, document_id)).reopen()
            await uow.documents.save(reopened)
            await uow.commit()
        return reopened
