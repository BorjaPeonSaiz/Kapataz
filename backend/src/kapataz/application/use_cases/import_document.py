"""Importar un PDF: alta del documento, su fichero y su tarea de ingesta (RF-IN-01, RF-IN-07).

Una transacción: se comprueba el duplicado, se guarda el fichero, se da de
alta el documento y se encola su ingesta (ADR-026). Si algo falla, no queda ni
el documento ni la tarea, y el fichero se borra.

Duplicados (RF-IN-07): el mismo PDF (mismo SHA-256 de sus bytes) en la misma
cuenta da ``DuplicateDocumentError`` con el documento que ya estaba. Antes de
escribir el fichero se busca por hash; si dos subidas iguales llegan a la vez,
las dos pasan esa búsqueda y la restricción única de la base de datos deja
entrar solo una: la otra recibe el mismo error y borra su fichero. En otra
cuenta, el mismo PDF es otro documento: la huella no se cruza entre cuentas.

El nombre del fichero es dato: se valida en el dominio y se enseña, pero no
forma la ruta del fichero (``FileStoragePort``).
"""

from uuid import uuid4

from kapataz.application.ports.file_storage import FileKey, FileNamespace, FileStoragePort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument


def source_file_key(document: SourceDocument) -> FileKey:
    """Clave del PDF de un documento: su cuenta y su id, nunca su nombre."""
    return FileKey(document.tenant_id, FileNamespace.SOURCE_DOCUMENTS, document.id)


class ImportDocument:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, storage: FileStoragePort, clock: Clock
    ) -> None:
        self._uow_factory = uow_factory
        self._storage = storage
        self._clock = clock

    async def execute(self, tenant_id: TenantId, filename: str, content: bytes) -> SourceDocument:
        document = SourceDocument.upload(
            id=SourceDocumentId(uuid4()),
            tenant_id=tenant_id,
            filename=filename,
            content_hash=ContentHash.of(content),
            at=self._clock.now(),
        )
        key = source_file_key(document)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            existing = await uow.documents.find_by_hash(document.content_hash)
            if existing is not None:
                raise DuplicateDocumentError(existing.id, existing.uploaded_at)
            await self._storage.save(key, content)
            try:
                await uow.documents.add(document)
                await uow.ingestion_queue.enqueue(tenant_id, document.id)
                await uow.commit()
            except BaseException:
                # Sin el documento confirmado, el fichero sobra.
                await self._storage.delete(key)
                raise
        return document
