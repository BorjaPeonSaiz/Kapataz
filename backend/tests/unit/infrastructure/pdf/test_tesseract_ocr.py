"""TesseractOcr con el binario real (ADR-010).

En Windows y en equipos sin Tesseract se omiten, salvo que
``KAPATAZ_REQUIRE_TESSERACT=1`` lo exija: el CI la define e instala
``tesseract-ocr`` y ``tesseract-ocr-spa``, así que allí corren siempre y fallan
si falta el binario. En local, con Docker y la misma base que la imagen,
como indica el informe del Bloque 4.
"""

import asyncio
import io
import json
import os
import shutil
import subprocess
import sys

import pytest
from PIL import Image

from kapataz.application.ports.pdf import MIB, OcrError, OcrTimeoutError, PageImage, TextWord
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from kapataz.infrastructure.pdf.tesseract_ocr import TSV_HEADER, TesseractOcr, parse_tsv_and_text
from synthetic.photo import PhotoProfile, Severity, photograph_pdf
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


def test_el_tiempo_agotado_se_distingue_de_los_demas_fallos():
    # Cualquier programa vale: con un tiempo de 0 no llega a responder.
    ocr = TesseractOcr(binary=sys.executable, timeout_seconds=0)
    with pytest.raises(OcrTimeoutError):
        asyncio.run(ocr.recognize(PageImage(page_number=1, png=b"", dpi=300)))


@requires_tesseract
@pytest.mark.owasp("A05")
def test_sin_memoria_tesseract_falla_en_vez_de_agotar_la_del_worker():
    buffer = io.BytesIO()
    Image.new("L", (3000, 3000), 255).save(buffer, format="PNG")
    image = PageImage(page_number=1, png=buffer.getvalue(), dpi=300)

    assert asyncio.run(TesseractOcr().recognize(image)).words == ()
    with pytest.raises(OcrError):
        asyncio.run(TesseractOcr(max_memory_bytes=48 * MIB).recognize(image))


@pytest.mark.req("RF-IN-10")
@pytest.mark.parametrize("photo", [True, False])
def test_solo_las_fotos_se_binarizan_por_zonas(monkeypatch, photo):
    class _LaunchedError(Exception):
        pass

    async def launch(*command: str, **_kwargs: object) -> None:
        raise _LaunchedError(*command)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    image = PageImage(page_number=1, png=b"", dpi=300)

    with pytest.raises(_LaunchedError) as launched:
        asyncio.run(TesseractOcr(binary="tesseract").recognize(image, photo=photo))

    assert ("thresholding_method=2" in launched.value.args) is photo


@requires_tesseract
@pytest.mark.req("RF-IN-10")
@pytest.mark.parametrize("profile", [PhotoProfile.GIRO, PhotoProfile.SOMBRA])
def test_una_foto_muy_girada_o_con_sombra_se_lee(profile):
    truth = json.loads(
        (pdf_support.REPO_ROOT / "evals" / "extraction" / "electricista/doc-003.json").read_text(
            "utf-8"
        )
    )
    original = (pdf_support.SAMPLES / "electricista/doc-003.pdf").read_bytes()
    photos = photograph_pdf(original, seed=1, profile=profile, severity=Severity.FUERTE)
    pdf = asyncio.run(PillowPhotoConverter().to_pdf(photos))

    document = asyncio.run(ReadDocumentText(PdfPlumberReader(), TesseractOcr())(pdf, photo=True))

    text = _compact(document.text)
    assert _compact(truth["extraction"]["number"]) in text
    assert _compact(truth["extraction"]["issuer"]["tax_id"]) in text


# ------------------------------------------------------------ texto y cajas en una pasada

TSV_SAMPLE = (
    f"{TSV_HEADER}\n"
    "1\t1\t0\t0\t0\t0\t0\t0\t2481\t3508\t-1\t\n"
    "4\t1\t1\t1\t1\t0\t300\t600\t900\t50\t-1\t\n"
    "5\t1\t1\t1\t1\t1\t300\t600\t250\t50\t95.5\tFACTURA\n"
    "5\t1\t1\t1\t1\t2\t600\t600\t600\t50\t91.0\tF-2026-0007\n"
    "5\t1\t1\t1\t1\t3\t1300\t600\t10\t50\t10.0\t \n"
    "FACTURA F-2026-0007\n"
    "\n"
    "Total 1.210,00 €\n"
)


@pytest.mark.req("RF-IN-06")
def test_separa_la_tabla_y_el_texto_y_pasa_las_cajas_a_puntos():
    result = parse_tsv_and_text(TSV_SAMPLE, dpi=300)

    assert result.text == "FACTURA F-2026-0007\n\nTotal 1.210,00 €\n"
    # 300 ppp: 300 px son 72 puntos; las cajas se redondean hacia fuera.
    assert result.words == (
        TextWord("FACTURA", 72, 144, 132, 156),
        TextWord("F-2026-0007", 144, 144, 288, 156),
    )


@pytest.mark.parametrize(
    "output",
    [
        "FACTURA F-1\n",  # sin la tabla
        f"{TSV_HEADER}\n5\t1\t1\n",  # filas cortadas
        f"{TSV_HEADER}\n5\t1\t1\t1\t1\t1\tx\t600\t250\t50\t95\tFACTURA\n",  # caja no numérica
    ],
)
def test_una_salida_con_otra_forma_es_un_error(output):
    with pytest.raises(ValueError, match=r"cabecera|columnas|invalid literal"):
        parse_tsv_and_text(output, dpi=300)


@requires_tesseract
@pytest.mark.req("RF-IN-06")
def test_el_ocr_real_da_texto_y_cajas_de_las_palabras():
    truth = json.loads(
        (pdf_support.REPO_ROOT / "evals" / "extraction" / "electricista/doc-002.json").read_text(
            "utf-8"
        )
    )
    data = (pdf_support.SAMPLES / "electricista/doc-002.pdf").read_bytes()
    document = asyncio.run(ReadDocumentText(PdfPlumberReader(), TesseractOcr())(data))
    [page] = document.pages
    assert page.words
    # El número del documento está entre las palabras, dentro de un A4 (595 × 842 puntos).
    number = _compact(truth["extraction"]["number"])
    boxes = [word for word in page.words if _compact(word.text) == number]
    assert boxes
    assert all(0 <= box.x0 < box.x1 <= 596 and 0 <= box.top < box.bottom <= 843 for box in boxes)


@pytest.mark.req("RF-IN-10")
def test_la_confianza_es_la_media_de_las_palabras_con_texto():
    # 95,5 y 91,0; la tercera palabra está en blanco y las filas de nivel 1 y 4 no cuentan.
    assert parse_tsv_and_text(TSV_SAMPLE, dpi=300).confidence == 93.25


@pytest.mark.req("RF-IN-10")
def test_sin_palabras_la_confianza_es_cero():
    output = f"{TSV_HEADER}\n1\t1\t0\t0\t0\t0\t0\t0\t2481\t3508\t-1\t\n\n"

    result = parse_tsv_and_text(output, dpi=300)

    assert result.words == ()
    assert result.confidence == 0.0
