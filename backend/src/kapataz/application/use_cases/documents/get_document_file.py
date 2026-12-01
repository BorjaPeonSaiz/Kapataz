"""El PDF original de un documento, para verlo al lado de la extracción (RF-IN-06).

El fichero se busca por la clave que se deriva del documento de la cuenta
(``source_file_key``), nunca por un nombre o una ruta que mande el usuario:
un documento de otra cuenta no existe y su fichero no se puede pedir (T-27).
"""

from dataclasses import dataclass

from kapataz.application.ports.file_storage import FileStoragePort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.documents.common import DocumentNotFoundError
from kapataz.application.use_cases.import_document import source_file_key
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.redaction import name_repr


@dataclass(frozen=True, slots=True)
class DocumentFile:
    filename: str
    content: bytes

    def __repr__(self) -> str:
        # El PDF entero lleva los datos del documento: solo su tamaño.
        return f"DocumentFile(filename={name_repr(self.filename)}, bytes={len(self.content)})"


class GetDocumentFile:
    def __init__(self, uow_factory: UnitOfWorkFactory, storage: FileStoragePort) -> None:
        self._uow_factory = uow_factory
        self._storage = storage

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> DocumentFile:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await uow.documents.get(document_id)
        if document is None:
            raise DocumentNotFoundError("El documento no existe.")
        return DocumentFile(document.filename, await self._storage.read(source_file_key(document)))
