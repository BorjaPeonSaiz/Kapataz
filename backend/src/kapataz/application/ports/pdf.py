"""PdfTextPort y OcrPort: el texto de un PDF, leído en nuestro servidor (ADR-010).

Un PDF importado es contenido no confiable (modelo de amenazas, LC-D y T-42):
puede estar cifrado, ser enorme, estar malformado o estar diseñado para agotar
la memoria o la CPU. El adaptador lo rechaza con un motivo tipado
(``PdfRejectionReason``) y un texto que se puede enseñar al usuario, nunca con
una excepción genérica.

A Claude nunca llega el PDF ni la imagen de una página: solo el texto que sale
de aquí, y después de seudonimizarlo (RN-11, ADR-030). Los metadatos del PDF y
las cajas de las palabras tampoco: se quedan en el servidor, para las reglas
locales de contenido sospechoso y para resaltar los campos en la revisión.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from kapataz.domain.documents.source_document import TextSource


class PdfRejectionReason(StrEnum):
    """Por qué no se lee un PDF. El valor es estable: se guarda y se muestra."""

    NOT_A_PDF = "no_es_pdf"
    TOO_LARGE = "demasiado_grande"
    TOO_MANY_PAGES = "demasiadas_paginas"
    PAGE_TOO_LARGE = "pagina_demasiado_grande"
    ENCRYPTED = "cifrado"
    MALFORMED = "malformado"
    NO_PAGES = "sin_paginas"
    TOO_MUCH_TEXT = "demasiado_texto"
    # Tiempo o memoria agotados al leerlo: PDF bomba, páginas con millones de
    # objetos o compresión diseñada para agotar la memoria.
    TOO_COMPLEX = "demasiado_complejo"


REJECTION_MESSAGES: Mapping[PdfRejectionReason, str] = MappingProxyType(
    {
        PdfRejectionReason.NOT_A_PDF: "El fichero no es un PDF.",
        PdfRejectionReason.TOO_LARGE: "El PDF es demasiado grande.",
        PdfRejectionReason.TOO_MANY_PAGES: "El PDF tiene demasiadas páginas.",
        PdfRejectionReason.PAGE_TOO_LARGE: "Una página del PDF es demasiado grande.",
        PdfRejectionReason.ENCRYPTED: (
            "El PDF está protegido con contraseña. Guárdalo sin contraseña y vuelve a subirlo."
        ),
        PdfRejectionReason.MALFORMED: "El PDF está dañado y no se puede leer.",
        PdfRejectionReason.NO_PAGES: "El PDF no tiene páginas.",
        PdfRejectionReason.TOO_MUCH_TEXT: (
            "El PDF tiene demasiado texto para ser una factura o un presupuesto."
        ),
        PdfRejectionReason.TOO_COMPLEX: (
            "El PDF es demasiado complejo y no se ha podido leer en el tiempo permitido."
        ),
    }
)


class PdfRejectedError(Exception):
    """El PDF no se lee. ``reason`` es el motivo tipado; ``str(error)``, el texto para el usuario.

    No lleva nada del contenido del PDF: se puede registrar tal cual.
    """

    def __init__(self, reason: PdfRejectionReason) -> None:
        self.reason = reason
        super().__init__(REJECTION_MESSAGES[reason])


MIB = 1024 * 1024


@dataclass(frozen=True, slots=True, kw_only=True)
class PdfLimits:
    """Límites de lectura de un PDF no confiable (T-42, LLM10).

    La especificación no los fija; son la propuesta del Bloque 4 (ver
    ``docs/04-evaluacion-ia.md`` y el informe del bloque). Están pensados para
    facturas y presupuestos: los 156 PDF sintéticos tienen 1 o 2 páginas y
    pesan menos de 1 MiB.
    """

    # Una factura escaneada a 300 ppp en color ocupa 1-3 MiB por página.
    max_bytes: int = 20 * MIB
    # El plan de verificación pide rechazar un PDF de 200 páginas.
    max_pages: int = 50
    # Lado mayor de una página en puntos (1/72 pulgadas): el de un A0. El
    # formato PDF admite 14 400 (5 m); una página así solo sirve para agotar
    # memoria al rasterizarla para el OCR.
    max_page_side_points: float = 3370.0
    # Una página A4 densa tiene unos 6000 caracteres. Más que esto no es una
    # factura y dispararía el consumo de tokens (LLM10).
    max_chars_per_page: int = 50_000
    # Tiempo de reloj para leer el texto de todo el documento y para
    # rasterizar sus páginas escaneadas. RNF-05: una página en menos de 30 s.
    read_timeout_seconds: float = 30.0
    render_timeout_seconds: float = 60.0
    # Memoria virtual del proceso aislado que abre el PDF (solo en Linux). Las
    # muestras se leen y se rasterizan con 128 MiB; 512 dejan margen para una
    # página de 40 megapíxeles sin comprometer el worker, que tiene 2048 MiB
    # (docker-compose.yml), unos 350 ocupados por spaCy y, desde el Bloque 5,
    # el modelo de embeddings (docs/operacion/despliegue.md §12.5).
    max_memory_bytes: int = 512 * MIB
    # Rasterización para el OCR: 300 ppp, bajando hasta 150 si la página es
    # grande, y nunca más de 40 megapíxeles (un A4 a 300 ppp son 8,7).
    ocr_dpi: int = 300
    ocr_min_dpi: int = 150
    ocr_max_pixels: int = 40_000_000


@dataclass(frozen=True, slots=True)
class TextWord:
    """Una palabra leída y su caja, para resaltar de dónde sale un campo (RF-IN-06).

    Caja en puntos PDF enteros desde la esquina superior izquierda de la
    página, la misma referencia que ``FieldLocation``: redondeada hacia fuera,
    para que la caja cubra siempre la palabra. Del OCR, convertida desde
    píxeles con los ppp de la rasterización.
    """

    text: str = field(repr=False)
    x0: int
    top: int
    x1: int
    bottom: int


@dataclass(frozen=True, slots=True)
class PdfPageText:
    """Texto de una página. ``needs_ocr``: la página es escaneada y su texto no sirve.

    ``words`` son las palabras de la capa de texto con su caja; vacío si la
    página es escaneada (las da el OCR) o si el lector no las conoce.
    """

    number: int
    # El texto de una factura lleva nombres, NIF y domicilios: fuera del repr,
    # como el de ``TextWord`` y ``RecognizedText``.
    text: str = field(repr=False)
    needs_ocr: bool
    words: tuple[TextWord, ...] = ()


@dataclass(frozen=True, slots=True)
class PdfMetadata:
    """Metadatos del PDF: diccionario ``/Info`` y texto del XMP (ADR-010, ADR-019).

    **Solo para analizarlos en local** (reglas de contenido sospechoso): nunca
    se seudonimizan ni se envían a Claude, porque no hacen falta para extraer
    nada y son un canal clásico de inyección (la trampa ``metadatos`` lleva la
    instrucción en ``/Subject``). Pueden llevar datos personales (``/Author``):
    el ``repr`` no muestra valores y no se registran. ``truncated`` dice que
    había más de lo que admite el lector y se ha cortado.
    """

    info: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    xmp: str = field(default="", repr=False)
    truncated: bool = False

    @property
    def text(self) -> str:
        """Todos los valores, uno por línea, para las reglas locales."""
        return "\n".join([*(value for _, value in self.info), self.xmp]).strip()

    def __repr__(self) -> str:
        return (
            f"PdfMetadata(info={len(self.info)}, xmp_chars={len(self.xmp)}, "
            f"truncated={self.truncated})"
        )


@dataclass(frozen=True, slots=True)
class PdfText:
    pages: tuple[PdfPageText, ...]
    metadata: PdfMetadata = field(default_factory=PdfMetadata)

    @property
    def pages_needing_ocr(self) -> tuple[int, ...]:
        return tuple(page.number for page in self.pages if page.needs_ocr)


@dataclass(frozen=True, slots=True)
class PageImage:
    """Página rasterizada en PNG para el OCR. Nunca sale del servidor (RN-11)."""

    page_number: int
    png: bytes
    dpi: int

    def __repr__(self) -> str:
        return f"PageImage(page_number={self.page_number}, dpi={self.dpi}, bytes={len(self.png)})"


class PdfTextPort(Protocol):
    """Lectura de PDF no confiables, aislada y con límites (``PdfPlumberReader``)."""

    async def read_text(self, data: bytes) -> PdfText:
        """Texto de cada página y cuáles son escaneadas. Lanza ``PdfRejectedError``."""
        ...

    async def render_pages(self, data: bytes, page_numbers: Sequence[int]) -> tuple[PageImage, ...]:
        """Rasteriza para el OCR las páginas pedidas (desde 1). Lanza ``PdfRejectedError``."""
        ...


class OcrError(Exception):
    """El OCR no ha podido leer la imagen: binario ausente, idioma sin instalar o tiempo agotado.

    No lleva texto reconocido ni nada de la imagen.
    """


class OcrTimeoutError(OcrError):
    """El OCR ha agotado su tiempo con esta imagen."""


@dataclass(frozen=True, slots=True)
class RecognizedText:
    """Lo que devuelve el OCR de una página: el texto y sus palabras con caja en puntos PDF.

    ``confidence`` es la confianza media de las palabras reconocidas, de 0 a
    100 (0 si no reconoce ninguna), o None si el OCR no la da. Decide si una
    foto se lee bien (RF-IN-10).
    """

    text: str = field(repr=False)
    words: tuple[TextWord, ...] = ()
    confidence: float | None = None

    def __repr__(self) -> str:
        return (
            f"RecognizedText(chars={len(self.text)}, words={len(self.words)}, "
            f"confidence={self.confidence})"
        )


class OcrPort(Protocol):
    """Reconocimiento de texto en español sobre una imagen (``TesseractOcr``).

    Sirve para las páginas escaneadas y para las fotos (RF-IN-10).
    """

    async def recognize(self, image: PageImage, *, photo: bool = False) -> RecognizedText:
        """Texto reconocido y sus palabras. Lanza ``OcrError`` si no se puede reconocer.

        Si agota el tiempo, ``OcrTimeoutError``.

        ``photo``: la página es una foto, con luz desigual, y no un escaneado.
        """
        ...


@dataclass(frozen=True, slots=True)
class DocumentPage:
    """Una página leída: el texto de la capa del PDF o el del OCR, y sus palabras con caja."""

    number: int
    # Mismo motivo que en ``PdfPageText``.
    text: str = field(repr=False)
    source: TextSource
    words: tuple[TextWord, ...] = field(default=(), repr=False)
    # La de ``RecognizedText``, en una página leída con OCR.
    ocr_confidence: float | None = None


@dataclass(frozen=True, slots=True)
class DocumentText:
    """El texto de un documento importado, tal como sale de ``ReadDocumentText``.

    Contenido no confiable (RN-05) y con datos personales: antes de llegar a
    Claude pasa por ``PseudonymizerPort`` (RN-11).
    """

    pages: tuple[DocumentPage, ...]
    # Solo para el análisis local: nunca va a Claude (ver ``PdfMetadata``).
    metadata: PdfMetadata = field(default_factory=PdfMetadata)

    @property
    def text(self) -> str:
        """Todas las páginas, separadas por un salto de página."""
        return "\f".join(page.text for page in self.pages)

    @property
    def ocr_pages(self) -> int:
        return sum(page.source is TextSource.OCR for page in self.pages)
