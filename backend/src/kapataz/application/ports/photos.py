"""PhotoConverterPort: las fotos de un documento, convertidas en su PDF (ADR-010, RF-IN-10).

Una foto subida es contenido no confiable, como un PDF (T-42): puede ser una
bomba de descompresión o estar hecha para romper el decodificador. El
adaptador la abre en el mismo proceso aislado que lee los PDF, con sus límites,
y la rechaza con un motivo tipado (``PhotoRejectionReason``).

El PDF que sale no lleva metadatos: ni los de la foto (EXIF, con la ubicación
GPS) ni los del documento. A Claude solo llega el texto que el OCR saque de él,
después de seudonimizarlo (RN-11).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from kapataz.domain.documents.source_document import MAX_PHOTOS_PER_DOCUMENT

MIB = 1024 * 1024


class PhotoRejectionReason(StrEnum):
    """Por qué no se convierte una foto. Los dos son definitivos (``docs/10`` §2)."""

    # Más píxeles de los admitidos, visto en la cabecera antes de decodificarla.
    TOO_LARGE = "foto_demasiado_grande"
    # No es JPEG ni PNG, está dañada, o agota el tiempo o la memoria al abrirla.
    INVALID = "foto_no_valida"


class PhotoRejectedError(Exception):
    """La foto no se convierte. No lleva nada de su contenido: se puede registrar tal cual."""

    def __init__(self, reason: PhotoRejectionReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


@dataclass(frozen=True, slots=True, kw_only=True)
class PhotoLimits:
    """Límites de las fotos de un documento (ADR-010, «Lectura de fotos», cifras de partida).

    La memoria y el proceso aislado son los de ``PdfLimits``.
    """

    max_photos: int = MAX_PHOTOS_PER_DOCUMENT
    # Por foto, tal como llega. La SPA la reduce antes a 3000 px en JPEG.
    max_photo_bytes: int = 8 * MIB
    # Por debajo del aviso de bomba de descompresión de Pillow (89 Mpx).
    max_pixels: int = 50_000_000
    # Lado mayor al reducirla: unos 250 ppp en un A4, por encima de los 150 que
    # necesita el OCR. Enderezarla puede dejar una página algo mayor.
    max_side: int = 3000
    # Resolución con la que la foto se convierte en página: el lado mayor de
    # 3000 px a 300 ppp es una página de 25,4 cm, y el OCR la rasteriza otra
    # vez a 300 ppp sin perder detalle.
    page_dpi: int = 300
    timeout_seconds: float = 30.0


class PhotoConverterPort(Protocol):
    """Fotos a PDF, aislado y con límites (``PillowPhotoConverter``)."""

    async def to_pdf(self, photos: Sequence[bytes]) -> bytes:
        """Un PDF con una página por foto, en orden y sin metadatos.

        Lanza ``PhotoRejectedError`` si alguna foto no se puede usar.
        """
        ...
