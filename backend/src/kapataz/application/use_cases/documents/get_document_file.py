"""El PDF original de un documento, para verlo al lado de la extracción (RF-IN-06).

El fichero se busca por la clave que se deriva del documento de la cuenta
(``source_file_key``), nunca por un nombre o una ruta que mande el usuario:
un documento de otra cuenta no existe y su fichero no se puede pedir (T-27).

Un documento de fotos no tiene PDF hasta que el worker las convierte, ni lo
tendrá si alguna no vale (RF-IN-10): es un 404 con su problema. En uno que se
subió como PDF, que falte el fichero es un fallo nuestro y sigue siendo un 500.
"""

from dataclasses import dataclass

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.file_storage import FileStoragePort, StoredFileNotFoundError
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.documents.common import DocumentNotFoundError
from kapataz.application.use_cases.import_document import source_file_key
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import DocumentOrigin
from kapataz.domain.redaction import name_repr


class DocumentWithoutPdfError(ApplicationError):
    """El documento es de fotos y no se han convertido en su PDF."""

    slug = "documento-sin-pdf"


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
        try:
            content = await self._storage.read(source_file_key(document))
        except StoredFileNotFoundError:
            if document.origin is DocumentOrigin.PHOTO:
                raise DocumentWithoutPdfError("El documento no tiene PDF.") from None
            raise
        return DocumentFile(document.filename, content)
