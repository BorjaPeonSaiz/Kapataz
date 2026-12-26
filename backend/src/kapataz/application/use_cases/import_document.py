"""Importar un PDF o unas fotos: alta del documento, su fichero y su ingesta (RF-IN-01, RF-IN-07).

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

Unas fotos (ADR-010) son un documento: su huella es la de las fotos en orden
y su nombre, «Foto del …, N hojas». Se guardan juntas en un fichero
(``photo_bundle``) hasta que la ingesta las convierte en el PDF del documento.
Si las mismas fotos ya eran un documento que falló por ellas, no es un
duplicado: ese documento vuelve a la cola con las fotos nuevas, porque las
suyas ya se borraron y no se puede reintentar de otra forma.
"""

from collections.abc import Sequence
from uuid import uuid4

from kapataz.application.photo_bundle import pack_photos
from kapataz.application.ports.file_storage import FileKey, FileNamespace, FileStoragePort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    SourceDocument,
    photo_document_filename,
)


def source_file_key(document: SourceDocument) -> FileKey:
    """Clave del PDF de un documento: su cuenta y su id, nunca su nombre."""
    return FileKey(document.tenant_id, FileNamespace.SOURCE_DOCUMENTS, document.id)


def photos_file_key(document: SourceDocument) -> FileKey:
    """Clave de las fotos de un documento, hasta que se convierten en su PDF."""
    return FileKey(document.tenant_id, FileNamespace.SOURCE_PHOTOS, document.id)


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
        return await self._store(document, source_file_key(document), content)

    async def execute_photos(self, tenant_id: TenantId, photos: Sequence[bytes]) -> SourceDocument:
        """Un documento de fotos, una por hoja y en orden. Las comprueba ``ImportPhotos``.

        Devuelve el que ya estaba, otra vez en la cola, si falló por sus fotos.
        """
        now = self._clock.now()
        document = SourceDocument.upload(
            id=SourceDocumentId(uuid4()),
            tenant_id=tenant_id,
            filename=photo_document_filename(now, len(photos)),
            content_hash=ContentHash.of_photos(photos),
            at=now,
            origin=DocumentOrigin.PHOTO,
        )
        bundle = pack_photos(photos)
        try:
            return await self._store(document, photos_file_key(document), bundle)
        except DuplicateDocumentError as duplicate:
            restarted = await self._restart(tenant_id, duplicate.existing_id, bundle)
            if restarted is None:
                raise
            return restarted

    async def _restart(
        self, tenant_id: TenantId, document_id: SourceDocumentId, bundle: bytes
    ) -> SourceDocument | None:
        """El documento que falló por estas fotos, otra vez en la cola. None si no es el caso.

        Los ficheros se cambian con el documento bloqueado: ni otra subida
        igual ni la ingesta que lo dio por fallido los tocan a la vez.
        """
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.documents.get_for_update(document_id)
            if current is None or not current.awaits_photos:
                return None
            restarted = current.reupload_photos()
            photos_key = photos_file_key(restarted)
            # Lo que dejó el intento anterior: el PDF de unas fotos que no se
            # leían bien se vuelve a hacer con la conversión de ahora.
            await self._storage.delete(photos_key)
            await self._storage.delete(source_file_key(restarted))
            await self._storage.save(photos_key, bundle)
            try:
                await uow.documents.save(restarted)
                await uow.ingestion_queue.enqueue(tenant_id, document_id)
                await uow.commit()
            except BaseException:
                await self._storage.delete(photos_key)
                raise
        return restarted

    async def _store(
        self, document: SourceDocument, key: FileKey, content: bytes
    ) -> SourceDocument:
        tenant_id = document.tenant_id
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
