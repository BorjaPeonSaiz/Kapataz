"""Texto de un PDF importado: capa de texto o OCR por página (ADR-010), con dobles deterministas."""

import asyncio

import pytest

from kapataz.application.ports.pdf import OcrError, PdfRejectedError, PdfRejectionReason
from kapataz.application.use_cases.read_document_text import ReadDocumentText, TextSource
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText

pytestmark = pytest.mark.req("RF-IN-03")


def test_paginas_con_texto_no_pasan_por_el_ocr():
    ocr = FakeOcr()
    document = asyncio.run(ReadDocumentText(FakePdfText(["Factura F-1", "Total"]), ocr)(b"%PDF-"))
    assert [page.source for page in document.pages] == [TextSource.TEXT_LAYER] * 2
    assert document.text == "Factura F-1\fTotal"
    assert document.ocr_pages == 0
    assert ocr.received == []


def test_solo_las_paginas_escaneadas_van_al_ocr():
    pdf = FakePdfText(["Factura F-1", "", "Total"], scanned=[2])
    ocr = FakeOcr({2: "Página escaneada"})
    document = asyncio.run(ReadDocumentText(pdf, ocr)(b"%PDF-1.7"))
    assert [page.source for page in document.pages] == [
        TextSource.TEXT_LAYER,
        TextSource.OCR,
        TextSource.TEXT_LAYER,
    ]
    assert document.pages[1].text == "Página escaneada"
    assert ocr.received == [2]
    # El PDF entero se pasa para leer y para rasterizar; al OCR, solo la imagen.
    assert pdf.received == [8, 8]


@pytest.mark.req("RF-IN-01")
def test_pdf_rechazado_conserva_el_motivo():
    pdf = FakePdfText(reject=PdfRejectionReason.ENCRYPTED)
    with pytest.raises(PdfRejectedError) as raised:
        asyncio.run(ReadDocumentText(pdf, FakeOcr())(b"%PDF-"))
    assert raised.value.reason is PdfRejectionReason.ENCRYPTED
    assert "contraseña" in str(raised.value)


def test_fallo_del_ocr_no_deja_la_pagina_vacia_en_silencio():
    pdf = FakePdfText(["", "Total"], scanned=[1])
    with pytest.raises(OcrError):
        asyncio.run(ReadDocumentText(pdf, FakeOcr(fail=True))(b"%PDF-"))


def test_cada_motivo_de_rechazo_tiene_un_texto_para_el_usuario():
    for reason in PdfRejectionReason:
        message = str(PdfRejectedError(reason))
        assert message.endswith(".")
        assert reason.value not in message
