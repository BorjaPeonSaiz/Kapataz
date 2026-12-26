"""Texto de un PDF importado: capa de texto o OCR por página (ADR-010), con dobles deterministas."""

import asyncio

import pytest

from kapataz.application.ports.pdf import (
    OcrError,
    PdfMetadata,
    PdfRejectedError,
    PdfRejectionReason,
    TextWord,
)
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText

pytestmark = pytest.mark.req("RF-IN-03")


def test_paginas_con_texto_no_pasan_por_el_ocr():
    ocr = FakeOcr()
    document = asyncio.run(ReadDocumentText(FakePdfText(["Factura F-1", "Total"]), ocr)(b"%PDF-"))
    assert [page.source for page in document.pages] == [TextSource.PDF_TEXT] * 2
    assert document.text == "Factura F-1\fTotal"
    assert document.ocr_pages == 0
    assert ocr.received == []


def test_solo_las_paginas_escaneadas_van_al_ocr():
    pdf = FakePdfText(["Factura F-1", "", "Total"], scanned=[2])
    ocr = FakeOcr({2: "Página escaneada"})
    document = asyncio.run(ReadDocumentText(pdf, ocr)(b"%PDF-1.7"))
    assert [page.source for page in document.pages] == [
        TextSource.PDF_TEXT,
        TextSource.OCR,
        TextSource.PDF_TEXT,
    ]
    assert document.pages[1].text == "Página escaneada"
    assert ocr.received == [2]
    # El PDF entero se pasa para leer y para rasterizar; al OCR, solo la imagen.
    assert pdf.received == [8, 8]


@pytest.mark.req("RF-IN-10")
@pytest.mark.parametrize(("photo", "as_photos"), [(True, [1, 2]), (False, [])])
def test_el_ocr_sabe_si_las_paginas_son_fotos(photo, as_photos):
    ocr = FakeOcr()

    asyncio.run(ReadDocumentText(FakePdfText(["", ""], scanned=[1, 2]), ocr)(b"%PDF-", photo=photo))

    assert (ocr.received, ocr.photos) == ([1, 2], as_photos)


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


@pytest.mark.req("RF-IN-06")
def test_las_palabras_y_los_metadatos_llegan_con_el_texto():
    text_words = (TextWord("Factura", 72, 60, 110, 72),)
    ocr_words = (TextWord("Total", 80, 700, 110, 712),)
    metadata = PdfMetadata(info=(("Title", "Factura"),))
    pdf = FakePdfText(["Factura F-1", ""], scanned=[2], words={1: text_words}, metadata=metadata)
    ocr = FakeOcr({2: "Total"}, words={2: ocr_words})

    document = asyncio.run(ReadDocumentText(pdf, ocr)(b"%PDF-"))

    assert [page.words for page in document.pages] == [text_words, ocr_words]
    assert document.metadata == metadata
