"""Documento de fotos: origen, huella, nombre y fallos de foto (RF-IN-01, RF-IN-07, RF-IN-10)."""

from datetime import UTC, datetime

import pytest

from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import InvalidSourceDocumentError
from kapataz.domain.documents.source_document import (
    MAX_PHOTOS_PER_DOCUMENT,
    DocumentOrigin,
    DocumentStatus,
    FailureReason,
    TextSource,
    photo_document_filename,
)
from tests.unit.domain.document_factories import read, uploaded

pytestmark = pytest.mark.req("RF-IN-01")

PHOTO_FAILURES = (
    FailureReason.PHOTO_UNREADABLE,
    FailureReason.PHOTO_TOO_LARGE,
    FailureReason.PHOTO_INVALID,
)


@pytest.mark.req("RF-IN-07")
def test_la_huella_de_unas_fotos_depende_de_las_fotos_y_de_su_orden():
    first, second = b"\xff\xd8\xff primera", b"\xff\xd8\xff segunda"

    together = ContentHash.of_photos([first, second])

    assert together == ContentHash.of_photos([first, second])
    assert together != ContentHash.of_photos([second, first])
    # No es la de los bytes seguidos: no se confunde dónde acaba cada foto.
    assert together != ContentHash.of(first + second)
    assert ContentHash.of_photos([first]) != ContentHash.of(first)
    with pytest.raises(InvalidSourceDocumentError):
        ContentHash.of_photos([])


@pytest.mark.parametrize(
    ("at", "sheets", "name"),
    [
        (datetime(2026, 12, 23, 10, 0, tzinfo=UTC), 1, "Foto del 23-12-2026, 1 hoja"),
        (datetime(2026, 12, 23, 10, 0, tzinfo=UTC), 2, "Foto del 23-12-2026, 2 hojas"),
        # La fecha es la de España: las 23:30 UTC del 31 ya son día 1 en Madrid.
        (datetime(2026, 12, 31, 23, 30, tzinfo=UTC), 5, "Foto del 01-01-2027, 5 hojas"),
    ],
)
def test_el_nombre_de_un_documento_de_fotos_dice_el_dia_y_las_hojas(at, sheets, name):
    assert photo_document_filename(at, sheets) == name
    # Es un nombre válido de documento.
    assert uploaded(name, DocumentOrigin.PHOTO).filename == name


@pytest.mark.parametrize("sheets", [0, MAX_PHOTOS_PER_DOCUMENT + 1])
def test_un_documento_de_fotos_lleva_de_1_a_5_hojas(sheets):
    with pytest.raises(InvalidSourceDocumentError):
        photo_document_filename(datetime(2026, 12, 23, tzinfo=UTC), sheets)


def test_un_pdf_leido_con_ocr_pasa_a_escaneado_y_una_foto_sigue_siendo_foto():
    assert read(TextSource.PDF_TEXT).origin is DocumentOrigin.PDF
    assert read(TextSource.OCR).origin is DocumentOrigin.SCAN
    assert read(TextSource.OCR, DocumentOrigin.PHOTO).origin is DocumentOrigin.PHOTO


def test_un_escaneado_no_se_sube_como_tal_ni_se_lee_con_la_capa_de_texto():
    with pytest.raises(InvalidSourceDocumentError):
        uploaded(origin=DocumentOrigin.SCAN)
    scan = read(TextSource.OCR)
    with pytest.raises(InvalidSourceDocumentError):
        type(scan)(
            id=scan.id,
            tenant_id=scan.tenant_id,
            filename=scan.filename,
            content_hash=scan.content_hash,
            uploaded_at=scan.uploaded_at,
            status=DocumentStatus.READ,
            origin=DocumentOrigin.SCAN,
            text_source=TextSource.PDF_TEXT,
        )


@pytest.mark.req("RF-IN-10")
@pytest.mark.parametrize("reason", PHOTO_FAILURES)
def test_un_fallo_de_foto_es_definitivo_y_solo_de_un_documento_de_fotos(reason):
    failed = uploaded(origin=DocumentOrigin.PHOTO).fail(reason)

    assert failed.status is DocumentStatus.FAILED
    assert reason.is_photo_failure
    assert not reason.is_retriable
    assert not reason.is_retried_automatically
    with pytest.raises(InvalidSourceDocumentError):
        uploaded().fail(reason)


def test_los_demas_fallos_no_son_de_foto():
    assert not any(
        reason.is_photo_failure for reason in FailureReason if reason not in PHOTO_FAILURES
    )
