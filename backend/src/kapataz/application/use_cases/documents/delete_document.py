"""Borrar un documento descartado o fallido, con su PDF (S4-11, ADR-039).

Nunca ha tenido histórico ni compra, así que no cuenta para nada. Los demás no
se borran: se excluyen (RN-08). La base de datos tampoco deja borrarlos.

Los ficheros se borran antes de confirmar. Si el disco falla, el documento
sigue ahí y el usuario puede repetirlo; al revés quedaría un PDF con datos
personales que nadie vería. Borrar cambia los datos de la cuenta: hace falta la
suscripción activa (RN-12).
"""

from kapataz.application.ports.file_storage import FileStoragePort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    document_for_update,
    require_active_subscription,
)
from kapataz.application.use_cases.import_document import photos_file_key, source_file_key
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId


class DeleteDocument:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        storage: FileStoragePort,
        subscriptions: SubscriptionPort,
    ) -> None:
        self._uow_factory = uow_factory
        self._storage = storage
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> None:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await document_for_update(uow, document_id)
            document.ensure_deletable()
            await uow.documents.delete(document_id)
            await self._storage.delete(photos_file_key(document))
            await self._storage.delete(source_file_key(document))
            await uow.commit()
