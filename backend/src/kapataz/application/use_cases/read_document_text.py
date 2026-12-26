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

from kapataz.application.ports.pdf import (
    DocumentPage,
    DocumentText,
    OcrError,
    OcrPort,
    PdfTextPort,
    RecognizedText,
)
from kapataz.domain.documents.source_document import TextSource


class ReadDocumentText:
    """Lanza ``PdfRejectedError`` si el PDF no se lee y ``OcrError`` si falla el OCR."""

    def __init__(self, pdf: PdfTextPort, ocr: OcrPort) -> None:
        self._pdf = pdf
        self._ocr = ocr

    async def __call__(self, data: bytes, *, photo: bool = False) -> DocumentText:
        """``photo``: el PDF sale de unas fotos, y el OCR lo tiene en cuenta (RF-IN-10)."""
        content = await self._pdf.read_text(data)
        recognized: dict[int, RecognizedText] = {}
        scanned = content.pages_needing_ocr
        if scanned:
            # Página a página: el OCR es lo más caro de la ingesta y el worker
            # tiene una sola CPU (docker-compose.yml).
            for image in await self._pdf.render_pages(data, scanned):
                recognized[image.page_number] = await self._ocr.recognize(image, photo=photo)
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
                    recognized[page.number].confidence,
                )
                if page.number in recognized
                else DocumentPage(page.number, page.text, TextSource.PDF_TEXT, page.words)
                for page in content.pages
            ),
            content.metadata,
        )
