"""Subir uno o varios PDF (RF-IN-01, RF-IN-07, ADR-010).

Cada fichero se importa con ``ImportDocument`` en su propia transacción: un
fichero que no es un PDF, que es demasiado grande o que ya estaba no detiene
los demás, y cada uno lleva su resultado.

Antes de importar:

- **Suscripción activa** (RN-12): sin ella no se crean documentos.
- **Como mucho ``MAX_FILES_PER_UPLOAD`` ficheros** por petición.
- **Tamaño** (ADR-010, 20 MiB): se leen como mucho 20 MiB + 1 byte de cada
  fichero, sin fiarse del tamaño declarado. La API corta antes el cuerpo de
  la petición entera, sin leerlo, si pasa de lo que caben todos los ficheros.
- **Tipo por el contenido:** un PDF empieza por ``%PDF-``. El tipo y el nombre
  que declara el navegador no cuentan. Lo demás (cifrado, páginas, memoria)
  lo comprueba la lectura en el worker, en un proceso aislado (ADR-010).
- **Nombre:** el que manda el navegador es dato de quien sube y solo se
  enseña. Se queda el último componente (sin rutas), sin caracteres de control
  y en 255 caracteres como mucho; nunca forma la ruta del fichero.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import MAX_FILENAME_LENGTH, SourceDocument
from kapataz.domain.redaction import masked_repr, name_repr

# ADR-010 (aprobado por Borja el 24/11/2026): 20 MiB por fichero.
MAX_PDF_BYTES: Final = 20 * 1024 * 1024
# ADR-010 (S4-01, Borja, 29/11/2026): 2 ficheros por petición, para que el
# cuerpo entero (41 MiB) quepa en los 50 MiB del nginx (ADR-014) y en el disco
# temporal de la api. El frontend sube en tandas de este tamaño.
MAX_FILES_PER_UPLOAD: Final = 2
PDF_SIGNATURE: Final = b"%PDF-"
DEFAULT_FILENAME: Final = "documento.pdf"
# Una extensión más larga no es una extensión: se recorta como el resto del nombre.
_MAX_SUFFIX_LENGTH: Final = 10


class NotAPdfError(ApplicationError):
    slug = "no-es-un-pdf"


class PdfTooLargeError(ApplicationError):
    slug = "pdf-demasiado-grande"


class TooManyFilesError(ApplicationError):
    slug = "demasiados-ficheros"


class IncomingFile(Protocol):
    """Un fichero de la petición. ``read(n)`` lee como mucho ``n`` bytes."""

    @property
    def filename(self) -> str | None: ...

    async def read(self, size: int = -1) -> bytes: ...


@dataclass(frozen=True, slots=True)
class Imported:
    filename: str
    document: SourceDocument

    def __repr__(self) -> str:
        # Mismo criterio que ``SourceDocument``: el nombre del fichero, con la inicial.
        return masked_repr(self, filename=name_repr)


@dataclass(frozen=True, slots=True)
class AlreadyImported:
    """RF-IN-07: la cuenta ya tenía ese PDF; no se ha duplicado."""

    filename: str
    error: DuplicateDocumentError

    def __repr__(self) -> str:
        return masked_repr(self, filename=name_repr)

    @property
    def existing_id(self) -> SourceDocumentId:
        return self.error.existing_id


@dataclass(frozen=True, slots=True)
class Rejected:
    """No se ha importado: no es un PDF o es demasiado grande."""

    filename: str
    error: ApplicationError

    def __repr__(self) -> str:
        return masked_repr(self, filename=name_repr)


type ImportOutcome = Imported | AlreadyImported | Rejected


def display_filename(raw: str | None) -> str:
    """Nombre que se enseña: el último componente, imprimible y de 255 caracteres como mucho."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    if len(name) > MAX_FILENAME_LENGTH:
        stem, dot, extension = name.rpartition(".")
        suffix = f".{extension}" if dot and stem and len(extension) < _MAX_SUFFIX_LENGTH else ""
        name = name[: MAX_FILENAME_LENGTH - len(suffix)].rstrip() + suffix
    return name or DEFAULT_FILENAME


def is_pdf(content: bytes) -> bool:
    return content.startswith(PDF_SIGNATURE)


class ImportDocuments:
    def __init__(self, import_document: ImportDocument, subscriptions: SubscriptionPort) -> None:
        self._import = import_document
        self._subscriptions = subscriptions

    async def execute(
        self, tenant_id: TenantId, files: Sequence[IncomingFile]
    ) -> tuple[ImportOutcome, ...]:
        if not 1 <= len(files) <= MAX_FILES_PER_UPLOAD:
            msg = f"Se suben de 1 a {MAX_FILES_PER_UPLOAD} ficheros cada vez."
            raise TooManyFilesError(msg)
        await require_active_subscription(self._subscriptions, tenant_id)
        return tuple([await self._one(tenant_id, file) for file in files])

    async def _one(self, tenant_id: TenantId, file: IncomingFile) -> ImportOutcome:
        filename = display_filename(file.filename)
        content = await file.read(MAX_PDF_BYTES + 1)
        if len(content) > MAX_PDF_BYTES:
            return Rejected(filename, PdfTooLargeError("El PDF pasa de 20 MiB."))
        if not is_pdf(content):
            return Rejected(filename, NotAPdfError("El fichero no es un PDF."))
        try:
            document = await self._import.execute(tenant_id, filename, content)
        except DuplicateDocumentError as duplicate:
            return AlreadyImported(filename, duplicate)
        return Imported(filename, document)
