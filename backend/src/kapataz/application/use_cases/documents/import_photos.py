"""Subir las fotos de un documento (RF-IN-01, RF-IN-07, RF-IN-10, ADR-010).

De 1 a ``MAX_PHOTOS_PER_DOCUMENT`` fotos, una por hoja y en orden, forman un
solo documento, que ``ImportDocument`` da de alta en una transacción. A
diferencia de los PDF, una foto que no vale rechaza la subida entera: sin una
de sus hojas, el documento estaría incompleto.

Antes de importar:

- **Suscripción activa** (RN-12).
- **Cuántas:** de 1 a 5 (``demasiadas-fotos``).
- **Tamaño** (8 MiB por foto): se leen como mucho 8 MiB + 1 byte de cada una,
  sin fiarse del tamaño declarado (``foto-demasiado-grande``). La API corta
  antes el cuerpo entero si pasa de lo que caben todas.
- **Tipo por el contenido:** JPEG o PNG por su firma (``foto-no-admitida``).
  El tipo y el nombre que declara el navegador no cuentan. Los píxeles, que la
  foto se pueda decodificar y todo lo demás lo comprueba la conversión en el
  worker, en el proceso aislado (ADR-010): aquí no se decodifica nada.
"""

from collections.abc import Sequence
from typing import Final

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.photos import PhotoLimits
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.documents.import_documents import (
    AlreadyImported,
    Imported,
    IncomingFile,
)
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.errors import DuplicateDocumentError

_LIMITS: Final = PhotoLimits()
MAX_PHOTOS_PER_UPLOAD: Final = _LIMITS.max_photos
MAX_PHOTO_BYTES: Final = _LIMITS.max_photo_bytes
JPEG_SIGNATURE: Final = b"\xff\xd8\xff"
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
# Nombre del resultado de una subida repetida: las fotos no traen uno útil, y
# el del documento que ya estaba lo da su id.
DUPLICATE_PHOTOS_NAME: Final = "Fotos"


class PhotoNotAllowedError(ApplicationError):
    slug = "foto-no-admitida"


class PhotoTooLargeError(ApplicationError):
    slug = "foto-demasiado-grande"


class TooManyPhotosError(ApplicationError):
    slug = "demasiadas-fotos"


def is_photo(content: bytes) -> bool:
    return content.startswith((JPEG_SIGNATURE, PNG_SIGNATURE))


class ImportPhotos:
    def __init__(self, import_document: ImportDocument, subscriptions: SubscriptionPort) -> None:
        self._import = import_document
        self._subscriptions = subscriptions

    async def execute(
        self, tenant_id: TenantId, files: Sequence[IncomingFile]
    ) -> Imported | AlreadyImported:
        """Lanza ``TooManyPhotosError``, ``PhotoTooLargeError`` o ``PhotoNotAllowedError``."""
        if not 1 <= len(files) <= MAX_PHOTOS_PER_UPLOAD:
            msg = f"Un documento lleva de 1 a {MAX_PHOTOS_PER_UPLOAD} fotos."
            raise TooManyPhotosError(msg)
        await require_active_subscription(self._subscriptions, tenant_id)
        photos = [await _read(file) for file in files]
        try:
            document = await self._import.execute_photos(tenant_id, photos)
        except DuplicateDocumentError as duplicate:
            return AlreadyImported(DUPLICATE_PHOTOS_NAME, duplicate)
        return Imported(document.filename, document)


async def _read(file: IncomingFile) -> bytes:
    content = await file.read(MAX_PHOTO_BYTES + 1)
    if len(content) > MAX_PHOTO_BYTES:
        msg = f"Una foto pasa de {MAX_PHOTO_BYTES // (1024 * 1024)} MiB."
        raise PhotoTooLargeError(msg)
    if not is_photo(content):
        raise PhotoNotAllowedError("Solo se admiten fotos en JPEG o PNG.")
    return content
