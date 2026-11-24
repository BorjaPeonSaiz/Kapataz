"""Texto de un PDF importado: capa de texto o, si la página es escaneada, OCR (ADR-010).

Es el primer paso de la ingesta (RF-IN-01, RF-IN-03). No abre transacción: la
tarea de la cola que lo use (ADR-026) guarda el resultado. El texto que sale de
aquí es contenido no confiable (RN-05) y todavía lleva datos personales: antes
de llegar a Claude pasa por ``PseudonymizerPort`` (RN-11).

Además del texto, cada página trae sus palabras con su caja (para resaltar los
campos en la revisión, RF-IN-06) y el documento trae sus metadatos (para las
reglas locales de contenido sospechoso). Ni las cajas ni los metadatos se
envían a Claude.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from kapataz.application.ports.pdf import (
    OcrError,
    OcrPort,
    PdfMetadata,
    PdfTextPort,
    RecognizedText,
    TextWord,
)


class TextSource(StrEnum):
    TEXT_LAYER = "texto"
    OCR = "ocr"


@dataclass(frozen=True, slots=True)
class DocumentPage:
    number: int
    text: str
    source: TextSource
    words: tuple[TextWord, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class DocumentText:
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


class ReadDocumentText:
    """Lanza ``PdfRejectedError`` si el PDF no se lee y ``OcrError`` si falla el OCR."""

    def __init__(self, pdf: PdfTextPort, ocr: OcrPort) -> None:
        self._pdf = pdf
        self._ocr = ocr

    async def __call__(self, data: bytes) -> DocumentText:
        content = await self._pdf.read_text(data)
        recognized: dict[int, RecognizedText] = {}
        scanned = content.pages_needing_ocr
        if scanned:
            # Página a página: el OCR es lo más caro de la ingesta y el worker
            # tiene una sola CPU (docker-compose.yml).
            for image in await self._pdf.render_pages(data, scanned):
                recognized[image.page_number] = await self._ocr.recognize(image)
            if set(scanned) - recognized.keys():
                # Una página escaneada sin texto no se da por leída en silencio.
                raise OcrError("Falta el OCR de alguna página escaneada.")
        return DocumentText(
            tuple(
                DocumentPage(
                    page.number,
                    recognized[page.number].text,
                    TextSource.OCR,
                    recognized[page.number].words,
                )
                if page.number in recognized
                else DocumentPage(page.number, page.text, TextSource.TEXT_LAYER, page.words)
                for page in content.pages
            ),
            content.metadata,
        )
