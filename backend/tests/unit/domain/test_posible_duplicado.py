"""Posible duplicado y confirmación rápida (RF-IN-05, RF-IN-06)."""

from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest

from kapataz.domain.documents.duplicates import duplicate_key
from kapataz.domain.documents.errors import ApprovalBlockedError, InvalidSourceDocumentError
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import ReviewReasonCode, ReviewSeverity
from kapataz.domain.documents.source_document import DocumentOrigin, DocumentStatus, TextSource
from tests.unit.domain.document_factories import (
    LATER,
    PROFESSIONAL,
    SUPPLIER_NIF,
    corrected,
    extraction,
    in_review,
    low,
    none,
    ok,
    party,
    read,
    supplier_extraction,
    uploaded,
)

OTHER = SourceDocumentId(uuid4())
DUPLICATE = ReviewReasonCode.POSSIBLE_DUPLICATE


@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize(
    "changes",
    [
        {"number": ok("2025 - 0042")},
        {"issuer": party("Otro nombre leído", SUPPLIER_NIF, None)},
        {"issuer": party("Suministros Ejemplo", f"ES{SUPPLIER_NIF}")},
        {"total": ok(None)},
    ],
)
def test_el_mismo_emisor_numero_y_fecha_dan_la_misma_clave(changes):
    first = supplier_extraction(number=ok("2025-0042"))
    assert duplicate_key(supplier_extraction(**changes)) == duplicate_key(first)


@pytest.mark.req("RF-IN-05")
def test_la_clase_no_cambia_la_clave():
    """El mismo papel leído como factura y como albarán sigue siendo el mismo papel."""
    keys = {duplicate_key(supplier_extraction(k)) for k in DocumentKind if k.is_supplier}
    assert len(keys) == 1
    assert None not in keys


@pytest.mark.req("RF-IN-05")
def test_sin_nif_se_compara_el_nombre_sin_espacios_ni_mayusculas():
    keys = {
        duplicate_key(supplier_extraction(issuer=party(name, None)))
        for name in ("Suministros Pérez", "SUMINISTROS  PÉREZ")
    }
    assert len(keys) == 1
    assert keys != {duplicate_key(supplier_extraction(issuer=party("Otro", None)))}


@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize(
    "changes",
    [
        {"number": ok("2025-0043")},
        {"issue_date": ok(date(2025, 3, 15))},
        {"issuer": party("Suministros Ejemplo", "B12345674")},
    ],
)
def test_otro_numero_otra_fecha_u_otro_emisor_no_son_el_mismo(changes):
    assert duplicate_key(supplier_extraction(**changes)) != duplicate_key(supplier_extraction())


@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize(
    "changes", [{"number": none()}, {"issue_date": none()}, {"issuer": party(None, None)}]
)
def test_sin_emisor_numero_o_fecha_no_hay_con_que_comparar(changes):
    assert duplicate_key(supplier_extraction(**changes)) is None


@pytest.mark.req("RF-IN-05")
def test_un_posible_duplicado_va_a_revision_hasta_aceptar_que_no_es_el_mismo():
    ready = in_review()
    flagged = ready.with_duplicate(OTHER)

    assert (ready.status, flagged.status) == (DocumentStatus.READY, DocumentStatus.NEEDS_REVIEW)
    [reason] = flagged.review_reasons
    assert (reason.code, reason.severity) == (DUPLICATE, ReviewSeverity.NEEDS_ACKNOWLEDGMENT)
    with pytest.raises(ApprovalBlockedError):
        flagged.confirm(at=LATER)
    approved, _ = flagged.confirm(acknowledged=frozenset({DUPLICATE}), at=LATER)
    assert approved.duplicate_of == OTHER
    # Si el otro se excluye, deja de avisar.
    assert flagged.with_duplicate(None) == ready


@pytest.mark.req("RF-IN-05")
def test_corregir_lo_leido_quita_el_aviso_y_fuera_de_revision_no_se_apunta():
    flagged = in_review().with_duplicate(OTHER)
    fixed = flagged.correct(
        corrected(extraction(), number=ok("2025-0099")), professional_tax_id=PROFESSIONAL
    )
    assert (fixed.duplicate_of, fixed.status) == (None, DocumentStatus.READY)
    excluded = in_review().exclude()
    assert excluded.with_duplicate(OTHER) == excluded


@pytest.mark.req("RF-IN-05")
def test_un_documento_sin_leer_o_el_mismo_no_pueden_ser_el_duplicado():
    unread, ready = uploaded(), in_review()
    with pytest.raises(InvalidSourceDocumentError):
        replace(unread, duplicate_of=OTHER)
    with pytest.raises(InvalidSourceDocumentError):
        replace(ready, duplicate_of=ready.id)


@pytest.mark.req("RF-IN-06")
def test_solo_un_pdf_con_texto_y_sin_motivos_admite_la_confirmacion_rapida():
    def of(document, source=None):
        return document.record_extraction(source or extraction(), professional_tax_id=PROFESSIONAL)

    ready = of(read())
    photo = of(read(TextSource.OCR, DocumentOrigin.PHOTO))
    scan = of(read(TextSource.OCR))
    assert scan.origin is DocumentOrigin.SCAN
    informative = of(read(), replace(extraction(), number=low("2025-0042")))

    assert ready.quick_confirm
    assert [d.quick_confirm for d in (photo, scan, informative)] == [False] * 3
    assert not ready.with_duplicate(OTHER).quick_confirm
    assert not ready.confirm(at=LATER)[0].quick_confirm


@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RF-IN-08")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_un_documento_propio_sin_nif_del_cliente_no_se_confirma_rapido(kind):
    # S9b-32: crearía un cliente nuevo sin proponer la fusión con uno del mismo nombre.
    with_tax_id = in_review(extraction(kind=kind))
    without = in_review(extraction(kind=kind, customer=party("Construcciones Ruiz", None)))

    assert with_tax_id.quick_confirm
    assert not without.quick_confirm


@pytest.mark.req("RF-IN-06")
def test_un_presupuesto_sin_nif_del_cliente_sigue_listo_para_aprobar():
    # No es un motivo de revisión: solo hay que abrirlo con el original al lado.
    quote = in_review(extraction(kind=DocumentKind.QUOTE, customer=party(tax_id=None)))
    assert (quote.status, quote.review_reasons) == (DocumentStatus.READY, ())
