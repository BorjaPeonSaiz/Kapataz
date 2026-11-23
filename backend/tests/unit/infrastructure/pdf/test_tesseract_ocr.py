"""TesseractOcr con el binario real (ADR-010).

En Windows y en equipos sin Tesseract se omiten, salvo que
``KAPATAZ_REQUIRE_TESSERACT=1`` lo exija: el CI la define e instala
``tesseract-ocr`` y ``tesseract-ocr-spa``, así que allí corren siempre y fallan
si falta el binario. En local, con Docker y la misma base que la imagen,
como indica el informe del Bloque 4.
"""

import asyncio
import json
import os
import shutil
import subprocess

import pytest

from kapataz.application.ports.pdf import OcrError, PageImage
from kapataz.application.use_cases.read_document_text import ReadDocumentText, TextSource
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from tests import pdf_support

REQUIRED = os.environ.get("KAPATAZ_REQUIRE_TESSERACT") == "1"
AVAILABLE = shutil.which("tesseract") is not None

pytestmark = pytest.mark.req("RF-IN-03")
requires_tesseract = pytest.mark.skipif(
    not AVAILABLE and not REQUIRED,
    reason="Tesseract no está instalado (KAPATAZ_REQUIRE_TESSERACT=1 lo exige en CI).",
)


def _compact(text: str) -> str:
    return "".join(text.split()).upper()


@requires_tesseract
def test_tesseract_instalado_con_espanol():
    binary = shutil.which("tesseract")
    assert binary is not None, "Falta el binario de Tesseract."
    assert TesseractOcr().available
    languages = subprocess.run(  # noqa: S603 - binario del sistema, sin entrada externa
        [binary, "--list-langs"], capture_output=True, text=True, check=True, timeout=30
    )
    assert "spa" in languages.stdout.split()


@requires_tesseract
@pytest.mark.parametrize("sample", ["albanil/doc-006", "electricista/doc-002"])
def test_ocr_de_una_muestra_escaneada(sample):
    truth = json.loads(
        (pdf_support.REPO_ROOT / "evals" / "extraction" / f"{sample}.json").read_text("utf-8")
    )
    data = (pdf_support.SAMPLES / f"{sample}.pdf").read_bytes()
    document = asyncio.run(ReadDocumentText(PdfPlumberReader(), TesseractOcr())(data))
    assert [page.source for page in document.pages] == [TextSource.OCR] * truth["pages"]
    text = _compact(document.text)
    # Número del documento y NIF del emisor: lo que la extracción necesita sí o sí.
    assert _compact(truth["extraction"]["number"]) in text
    assert _compact(truth["extraction"]["issuer"]["tax_id"]) in text


@requires_tesseract
def test_imagen_ilegible_lanza_ocr_error():
    with pytest.raises(OcrError):
        asyncio.run(TesseractOcr().recognize(PageImage(page_number=1, png=b"no es png", dpi=300)))


def test_sin_binario_lanza_ocr_error():
    ocr = TesseractOcr()
    ocr._binary = None  # el constructor lo busca en el PATH; aquí se simula que no está
    with pytest.raises(OcrError, match="no está instalado"):
        asyncio.run(ocr.recognize(PageImage(page_number=1, png=b"", dpi=300)))
