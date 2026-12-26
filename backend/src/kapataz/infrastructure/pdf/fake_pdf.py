"""FakePdfText, FakeOcr, FakePdfRender y FakePhotoConverter: dobles deterministas (ADR-008)."""

from collections.abc import Mapping, Sequence

from kapataz.application.ports.pdf import (
    OcrError,
    OcrTimeoutError,
    PageImage,
    PdfMetadata,
    PdfPageText,
    PdfRejectedError,
    PdfRejectionReason,
    PdfText,
    RecognizedText,
    TextWord,
)
from kapataz.application.ports.pdf_render import CommercialDocument
from kapataz.application.ports.photos import PhotoRejectedError, PhotoRejectionReason

FAKE_PNG_PREFIX = b"fake-png:"


class FakePdfText:
    """Devuelve las páginas que se le dan, sin abrir el PDF.

    ``pages`` son los textos de cada página; las de ``scanned`` se marcan como
    escaneadas y se devuelven sin texto. ``reject`` simula un PDF rechazado.
    ``received`` guarda cuántos bytes llegan, para comprobar que se le pasa el
    fichero y no otra cosa. ``words`` (por página, desde 1) y ``metadata``
    simulan las cajas de las palabras y los metadatos del PDF.
    """

    def __init__(
        self,
        pages: Sequence[str] = ("",),
        *,
        scanned: Sequence[int] = (),
        reject: PdfRejectionReason | None = None,
        words: Mapping[int, Sequence[TextWord]] | None = None,
        metadata: PdfMetadata | None = None,
    ) -> None:
        self._pages = tuple(pages)
        self._scanned = frozenset(scanned)
        self._reject = reject
        self._words = {number: tuple(items) for number, items in (words or {}).items()}
        self._metadata = metadata or PdfMetadata()
        self.received: list[int] = []

    async def read_text(self, data: bytes) -> PdfText:
        self.received.append(len(data))
        if self._reject is not None:
            raise PdfRejectedError(self._reject)
        return PdfText(
            tuple(
                PdfPageText(
                    number=number,
                    text="" if number in self._scanned else text,
                    needs_ocr=number in self._scanned,
                    words=() if number in self._scanned else self._words.get(number, ()),
                )
                for number, text in enumerate(self._pages, start=1)
            ),
            self._metadata,
        )

    async def render_pages(self, data: bytes, page_numbers: Sequence[int]) -> tuple[PageImage, ...]:
        self.received.append(len(data))
        if self._reject is not None:
            raise PdfRejectedError(self._reject)
        return tuple(
            PageImage(page_number=number, png=FAKE_PNG_PREFIX + str(number).encode(), dpi=300)
            for number in page_numbers
        )


class FakeOcr:
    """Devuelve un texto fijo por página. ``fail`` simula un OCR que falla y
    ``timeout``, uno que agota el tiempo.

    ``confidence`` es la confianza de cada página (por defecto, 95).
    """

    def __init__(
        self,
        texts: Mapping[int, str] | None = None,
        *,
        fail: bool = False,
        timeout: bool = False,
        words: Mapping[int, Sequence[TextWord]] | None = None,
        confidence: Mapping[int, float] | None = None,
    ) -> None:
        self._texts = dict(texts or {})
        self._fail = fail
        self._timeout = timeout
        self._words = {number: tuple(items) for number, items in (words or {}).items()}
        self._confidence = dict(confidence or {})
        self.received: list[int] = []
        # Páginas pedidas como foto.
        self.photos: list[int] = []

    async def recognize(self, image: PageImage, *, photo: bool = False) -> RecognizedText:
        self.received.append(image.page_number)
        if photo:
            self.photos.append(image.page_number)
        if self._fail:
            raise OcrError("FakeOcr: fallo simulado.")
        if self._timeout:
            raise OcrTimeoutError("FakeOcr: tiempo agotado simulado.")
        return RecognizedText(
            self._texts.get(image.page_number, ""),
            self._words.get(image.page_number, ()),
            self._confidence.get(image.page_number, 95.0),
        )


class FakePdfRender:
    """Guarda cada documento que se le pide y devuelve un PDF de pega (RF-PR-06)."""

    def __init__(self) -> None:
        self.documents: list[CommercialDocument] = []

    async def render(self, document: CommercialDocument) -> bytes:
        self.documents.append(document)
        return b"%PDF-1.4 fake " + (document.number or "borrador").encode()


class FakePhotoConverter:
    """Guarda las fotos que recibe y devuelve un PDF de pega. ``reject`` simula un rechazo."""

    def __init__(self, *, reject: PhotoRejectionReason | None = None) -> None:
        self._reject = reject
        self.received: list[tuple[bytes, ...]] = []

    async def to_pdf(self, photos: Sequence[bytes]) -> bytes:
        self.received.append(tuple(photos))
        if self._reject is not None:
            raise PhotoRejectedError(self._reject)
        return b"%PDF-1.4 fake fotos " + str(len(photos)).encode()
