"""Agregado SourceDocument: estados de la ingesta, revisión y aprobación.

RF-IN-01 a RF-IN-09 y RN-08.
"""

from collections.abc import Callable
from dataclasses import replace
from uuid import uuid4

import pytest

from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import (
    ApprovalBlockedError,
    DuplicateDocumentError,
    InvalidDocumentTransitionError,
    InvalidSourceDocumentError,
)
from kapataz.domain.documents.extraction import DocumentKind, ExtractionOrigin
from kapataz.domain.documents.historical import HistoricalInvoice, HistoricalQuote
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import (
    ReviewReasonCode,
    SuspiciousContent,
    SuspiciousContentSource,
)
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
    TextSource,
)
from tests.unit.domain.document_factories import (
    CUSTOMER_ID,
    LATER,
    NOW,
    PROFESSIONAL,
    TENANT,
    corrected,
    extraction,
    in_review,
    low,
    party,
    read,
    uploaded,
)

Status = DocumentStatus
SUSPICIOUS = (SuspiciousContent(SuspiciousContentSource.TEXT, 1),)


def _approve(
    document: SourceDocument, acknowledged: frozenset[ReviewReasonCode] = frozenset()
) -> tuple[SourceDocument, HistoricalInvoice | HistoricalQuote]:
    return document.approve(
        historical_id=uuid4(), customer_id=CUSTOMER_ID, acknowledged=acknowledged, at=LATER
    )


def _approved() -> SourceDocument:
    return _approve(in_review())[0]


def _discarded() -> SourceDocument:
    return read().discard_as_other(OtherDocumentKind.PURCHASE_ORDER)


def _failed(reason: FailureReason = FailureReason.AI_UNAVAILABLE) -> SourceDocument:
    return uploaded().fail(reason)


def _excluded() -> SourceDocument:
    return in_review().exclude()


def _excluded_failed() -> SourceDocument:
    return _failed(FailureReason.ENCRYPTED).exclude()


def _excluded_discarded() -> SourceDocument:
    return _discarded().exclude()


# ------------------------------------------------------------ camino feliz


@pytest.mark.req("RF-IN-01")
def test_un_documento_subido_empieza_sin_leer() -> None:
    document = uploaded()
    assert document.status is Status.UPLOADED
    assert document.kind is None
    assert document.extraction is None
    assert document.review_reasons == ()
    assert not document.counts_for_queries


@pytest.mark.req("RF-IN-06")
def test_camino_completo_hasta_el_historico() -> None:
    document = in_review()
    assert document.status is Status.READY
    assert document.kind is DocumentKind.INVOICE
    assert not document.counts_for_queries

    approved, historical = _approve(document)

    assert approved.status is Status.APPROVED
    assert approved.approved_at == LATER
    assert approved.counts_for_queries
    assert isinstance(historical, HistoricalInvoice)
    assert historical.source_document_id == document.id
    assert historical.tenant_id == TENANT
    assert historical.customer_id == CUSTOMER_ID
    assert historical.approved_at == LATER


@pytest.mark.req("RF-IN-06")
def test_un_presupuesto_aprobado_da_un_presupuesto_historico() -> None:
    _, historical = _approve(in_review(extraction(kind=DocumentKind.QUOTE)))
    assert isinstance(historical, HistoricalQuote)


# ------------------------------------------------------------ escenario «Extracción que no cuadra»


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RN-08")
def test_escenario_extraccion_que_no_cuadra() -> None:
    document = in_review(extraction(total="1300.00"))

    assert document.status is Status.NEEDS_REVIEW
    [reason] = document.review_reasons
    assert reason.detail == "el total no coincide con base + IVA − IRPF (diferencia 90,00 €)"
    assert not document.counts_for_queries


# ------------------------------------------------------------ clasificación (RF-IN-02)


@pytest.mark.req("RF-IN-02")
def test_un_otro_se_descarta_con_motivo_visible() -> None:
    document = _discarded()
    assert document.status is Status.DISCARDED
    assert document.kind is DocumentKind.OTHER
    assert document.discard_reason == ("No se importa: es una hoja de pedido.")
    assert not document.counts_for_queries


@pytest.mark.req("RF-IN-02")
@pytest.mark.parametrize("other", list(OtherDocumentKind))
def test_cada_clase_de_otro_tiene_su_motivo(other: OtherDocumentKind) -> None:
    reason = read().discard_as_other(other).discard_reason
    assert reason is not None
    assert reason.startswith("No se importa: ")


@pytest.mark.req("RF-IN-02")
def test_el_usuario_rescata_un_descartado_y_se_extrae_con_su_clase() -> None:
    rescued = _discarded().reclassify(DocumentKind.QUOTE)
    assert rescued.status is Status.READ
    assert rescued.kind is DocumentKind.QUOTE
    assert rescued.discard_reason is None

    with pytest.raises(InvalidDocumentTransitionError, match="fijó el usuario"):
        rescued.discard_as_other(OtherDocumentKind.UNKNOWN)
    with pytest.raises(InvalidDocumentTransitionError, match="clase que fijó"):
        rescued.record_extraction(
            extraction(kind=DocumentKind.INVOICE), professional_tax_id=PROFESSIONAL
        )
    assert (
        rescued.record_extraction(
            extraction(kind=DocumentKind.QUOTE), professional_tax_id=PROFESSIONAL
        ).status
        is Status.READY
    )


@pytest.mark.req("RF-IN-02")
def test_no_se_rescata_como_otro() -> None:
    with pytest.raises(InvalidDocumentTransitionError):
        _discarded().reclassify(DocumentKind.OTHER)


# ------------------------------------------------------------ revisión y corrección (RF-IN-06)


@pytest.mark.req("RF-IN-06")
def test_corregir_revalida_y_puede_dejarlo_listo() -> None:
    document = in_review(extraction(total="1300.00"))
    fixed = document.correct(
        corrected(extraction(), kind=DocumentKind.INVOICE), professional_tax_id=PROFESSIONAL
    )

    assert fixed.status is Status.READY
    assert fixed.extraction is not None
    assert fixed.extraction.is_corrected
    assert fixed.review_reasons == ()


@pytest.mark.req("RF-IN-06")
def test_corregir_puede_dejarlo_en_revision_y_cambiar_la_clase() -> None:
    document = in_review()
    fixed = document.correct(
        corrected(extraction(kind=DocumentKind.QUOTE, total="1.00")),
        professional_tax_id=PROFESSIONAL,
        kind_chosen=True,
    )
    assert fixed.status is Status.NEEDS_REVIEW
    assert fixed.kind is DocumentKind.QUOTE


@pytest.mark.req("RF-IN-06")
def test_una_correccion_es_una_extraccion_nueva_de_revision() -> None:
    document = in_review()
    with pytest.raises(InvalidDocumentTransitionError, match="extracción de revisión"):
        document.correct(extraction(), professional_tax_id=PROFESSIONAL)
    assert document.extraction is not None
    same_id = replace(document.extraction, origin=ExtractionOrigin.REVIEW)
    with pytest.raises(InvalidDocumentTransitionError, match="extracción nueva"):
        document.correct(same_id, professional_tax_id=PROFESSIONAL)


@pytest.mark.req("RF-IN-03")
def test_la_primera_extraccion_es_la_del_modelo() -> None:
    with pytest.raises(InvalidDocumentTransitionError):
        read().record_extraction(
            extraction(origin=ExtractionOrigin.REVIEW), professional_tax_id=PROFESSIONAL
        )


@pytest.mark.req("RF-IN-05")
def test_el_contenido_sospechoso_sobrevive_a_las_correcciones() -> None:
    document = read().record_extraction(extraction(), SUSPICIOUS, professional_tax_id=PROFESSIONAL)
    assert document.status is Status.NEEDS_REVIEW
    fixed = document.correct(corrected(extraction()), professional_tax_id=PROFESSIONAL)
    assert fixed.suspicious_content == SUSPICIOUS
    assert [r.code for r in fixed.review_reasons] == [ReviewReasonCode.SUSPICIOUS_CONTENT]


# ------------------------------------------------------------ aprobación


@pytest.mark.req("RF-IN-06")
def test_no_se_aprueba_con_motivos_sin_aceptar() -> None:
    document = in_review(extraction(total="1300.00"))
    with pytest.raises(ApprovalBlockedError) as error:
        _approve(document)
    [reason] = error.value.reasons
    assert reason.code is ReviewReasonCode.TOTAL_MISMATCH
    assert error.value.slug == "aprobacion-bloqueada"
    assert "el total no coincide" in str(error.value)


@pytest.mark.req("RF-IN-06")
def test_se_aprueba_manteniendo_el_total_tal_como_esta() -> None:
    document = in_review(extraction(total="1300.00"))
    approved, historical = _approve(document, frozenset({ReviewReasonCode.TOTAL_MISMATCH}))
    assert approved.status is Status.APPROVED
    assert historical.printed_total.amount == 1300
    assert not historical.matches_printed_total


@pytest.mark.req("RF-IN-06")
def test_lo_que_falta_no_se_acepta_se_corrige() -> None:
    document = in_review(extraction(number=None))
    with pytest.raises(ApprovalBlockedError):
        _approve(document, frozenset(ReviewReasonCode))


@pytest.mark.req("RF-IN-04")
def test_la_confianza_baja_no_impide_aprobar() -> None:
    customer = replace(party(), address=low("Calle Alta 3, 39001 Santander"))
    document = in_review(extraction(customer=customer))
    assert document.status is Status.NEEDS_REVIEW
    assert _approve(document)[0].status is Status.APPROVED


@pytest.mark.req("RF-IN-06")
def test_aprobar_recalcula_los_motivos_aunque_el_estado_diga_listo() -> None:
    # Un documento guardado como listo con reglas antiguas no se aprueba a ciegas.
    stale = replace(in_review(extraction(total="1300.00")), status=Status.READY)
    with pytest.raises(ApprovalBlockedError):
        _approve(stale)


# ------------------------------------------------------------ exclusión (RN-08)


@pytest.mark.req("RN-08")
def test_excluir_un_aprobado_lo_retira_de_las_consultas() -> None:
    excluded = _approved().exclude()
    assert excluded.status is Status.EXCLUDED
    assert excluded.approved_at is None
    assert not excluded.counts_for_queries


@pytest.mark.req("RF-IN-09")
def test_un_aprobado_no_se_corrige_se_excluye_y_se_reabre() -> None:
    approved = _approved()
    with pytest.raises(InvalidDocumentTransitionError):
        approved.correct(corrected(extraction()), professional_tax_id=PROFESSIONAL)
    reopened = approved.exclude().reopen()
    assert reopened.status is Status.READY
    flagged = in_review(extraction(total="1300.00")).exclude().reopen()
    assert flagged.status is Status.NEEDS_REVIEW


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize("reason", list(FailureReason))
@pytest.mark.parametrize("before_reading", [True, False], ids=["sin_leer", "leido"])
def test_un_fallido_se_excluye_y_al_reabrirlo_vuelve_a_fallido(
    reason: FailureReason, *, before_reading: bool
) -> None:
    # Un fallo de foto solo lo tiene un documento de fotos, leído con OCR.
    origin = DocumentOrigin.PHOTO if reason.is_photo_failure else DocumentOrigin.PDF
    source = TextSource.OCR if reason.is_photo_failure else TextSource.PDF_TEXT
    failed = (uploaded(origin=origin) if before_reading else read(source, origin)).fail(reason)
    excluded = failed.exclude()
    assert excluded.status is Status.EXCLUDED
    assert excluded.failure is reason
    assert excluded.text_source is failed.text_source
    assert excluded.extraction is None
    assert not excluded.counts_for_queries
    assert excluded.review_reasons == ()

    reopened = excluded.reopen()
    assert reopened == failed


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize("reason", [FailureReason.ENCRYPTED, FailureReason.AI_UNAVAILABLE])
def test_un_fallido_excluido_no_se_reintenta_sin_reabrirlo(reason: FailureReason) -> None:
    excluded = _failed(reason).exclude()
    with pytest.raises(InvalidDocumentTransitionError, match="«excluded»"):
        excluded.retry()
    if reason.is_retriable:
        assert excluded.reopen().retry().status is Status.UPLOADED


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-02")
def test_un_descartado_se_excluye_y_al_reabrirlo_vuelve_a_descartado() -> None:
    discarded = _discarded()
    excluded = discarded.exclude()
    assert excluded.status is Status.EXCLUDED
    assert excluded.discarded_as is OtherDocumentKind.PURCHASE_ORDER
    assert excluded.kind is DocumentKind.OTHER
    assert excluded.discard_reason == discarded.discard_reason
    assert not excluded.counts_for_queries
    with pytest.raises(InvalidDocumentTransitionError, match="«excluded»"):
        excluded.reclassify(DocumentKind.INVOICE)

    reopened = excluded.reopen()
    assert reopened == discarded
    assert reopened.reclassify(DocumentKind.INVOICE).status is Status.READ


@pytest.mark.req("RN-08")
def test_reabrir_un_aprobado_excluido_no_recupera_la_aprobacion() -> None:
    reopened = _approved().exclude().reopen()
    assert reopened.status is Status.READY
    assert reopened.approved_at is None
    assert not reopened.counts_for_queries


# ------------------------------------------------------------ fallos


@pytest.mark.req("RF-IN-01")
def test_un_fallo_reintentable_vuelve_a_la_cola() -> None:
    failed = read().fail(FailureReason.AI_UNAVAILABLE)
    assert failed.status is Status.FAILED
    assert failed.failure is FailureReason.AI_UNAVAILABLE

    retried = failed.retry()
    assert retried.status is Status.UPLOADED
    assert retried.failure is None
    assert retried.text_source is None


@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize(
    "reason", [FailureReason.ENCRYPTED, FailureReason.UNREADABLE, FailureReason.TOO_LARGE]
)
def test_un_pdf_cifrado_ilegible_o_enorme_no_se_reintenta(reason: FailureReason) -> None:
    assert not reason.is_retriable
    with pytest.raises(InvalidDocumentTransitionError, match=reason.message):
        _failed(reason).retry()


@pytest.mark.req("RF-IN-10")
@pytest.mark.parametrize("reason", [r for r in FailureReason if r.is_photo_failure])
def test_un_documento_que_fallo_por_sus_fotos_se_reactiva_al_volver_a_subirlas(
    reason: FailureReason,
) -> None:
    failed = replace(uploaded(), origin=DocumentOrigin.PHOTO).fail(reason)
    assert failed.awaits_photos

    again = failed.reupload_photos()

    assert again == replace(uploaded(), id=failed.id, origin=DocumentOrigin.PHOTO)
    assert not again.awaits_photos


@pytest.mark.req("RF-IN-10")
def test_solo_se_reactiva_un_fallido_por_sus_fotos() -> None:
    photo = replace(uploaded(), origin=DocumentOrigin.PHOTO)
    failed = photo.fail(FailureReason.PHOTO_INVALID)
    for document in (photo, photo.fail(FailureReason.INTERNAL), failed.exclude()):
        assert not document.awaits_photos
        with pytest.raises(InvalidDocumentTransitionError, match="no espera"):
            document.reupload_photos()


@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize("reason", list(FailureReason))
def test_cada_fallo_tiene_su_mensaje(reason: FailureReason) -> None:
    assert reason.message
    assert reason.message == reason.message.strip()


@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize("reason", list(FailureReason))
def test_la_cola_no_repite_una_extraccion_invalida_ni_el_limite_agotado(
    reason: FailureReason,
) -> None:
    manual_only = {FailureReason.INVALID_EXTRACTION, FailureReason.AI_LIMIT_REACHED}
    expected = reason.is_retriable and reason not in manual_only
    assert reason.is_retried_automatically is expected


@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize(
    "reason", [FailureReason.INVALID_EXTRACTION, FailureReason.AI_LIMIT_REACHED]
)
def test_lo_que_la_cola_no_repite_se_puede_reintentar_a_mano(reason: FailureReason) -> None:
    retried = _failed(reason).retry()
    assert retried.status is Status.UPLOADED


@pytest.mark.req("RN-11")
def test_si_falla_la_seudonimizacion_se_puede_reintentar() -> None:
    assert FailureReason.PSEUDONYMIZATION_FAILED.is_retriable


# ------------------------------------------------------------ transiciones no permitidas


_FACTORIES: dict[Status, Callable[[], SourceDocument]] = {
    Status.UPLOADED: uploaded,
    Status.READ: read,
    Status.NEEDS_REVIEW: lambda: in_review(extraction(total="1300.00")),
    Status.READY: in_review,
    Status.APPROVED: _approved,
    Status.DISCARDED: _discarded,
    Status.EXCLUDED: _excluded,
    Status.FAILED: _failed,
}

_ACTIONS: dict[str, tuple[Callable[[SourceDocument], object], frozenset[Status]]] = {
    "mark_read": (lambda d: d.mark_read(TextSource.OCR), frozenset({Status.UPLOADED})),
    "fail": (lambda d: d.fail(FailureReason.INTERNAL), frozenset({Status.UPLOADED, Status.READ})),
    "retry": (lambda d: d.retry(), frozenset({Status.FAILED})),
    "discard_as_other": (
        lambda d: d.discard_as_other(OtherDocumentKind.UNKNOWN),
        frozenset({Status.READ}),
    ),
    "reclassify": (lambda d: d.reclassify(DocumentKind.INVOICE), frozenset({Status.DISCARDED})),
    "record_extraction": (
        lambda d: d.record_extraction(extraction(), professional_tax_id=PROFESSIONAL),
        frozenset({Status.READ}),
    ),
    "correct": (
        lambda d: d.correct(corrected(extraction()), professional_tax_id=PROFESSIONAL),
        frozenset({Status.NEEDS_REVIEW, Status.READY}),
    ),
    "approve": (
        lambda d: _approve(d, frozenset(ReviewReasonCode)),
        frozenset({Status.NEEDS_REVIEW, Status.READY}),
    ),
    "exclude": (
        lambda d: d.exclude(),
        frozenset(
            {Status.NEEDS_REVIEW, Status.READY, Status.APPROVED, Status.FAILED, Status.DISCARDED}
        ),
    ),
    "reopen": (lambda d: d.reopen(), frozenset({Status.EXCLUDED})),
}


@pytest.mark.req("RF-IN-06")
@pytest.mark.parametrize("status", list(Status))
@pytest.mark.parametrize("action", list(_ACTIONS))
def test_matriz_de_transiciones(status: Status, action: str) -> None:
    run, allowed = _ACTIONS[action]
    document = _FACTORIES[status]()
    assert document.status is status
    if status in allowed:
        run(document)
    else:
        with pytest.raises(InvalidDocumentTransitionError, match=f"«{status}»"):
            run(document)


@pytest.mark.req("RN-08")
@pytest.mark.parametrize(
    "factory", [_excluded_failed, _excluded_discarded], ids=["desde_fallido", "desde_descartado"]
)
@pytest.mark.parametrize("action", list(_ACTIONS))
def test_un_excluido_sin_extraccion_solo_se_reabre(
    factory: Callable[[], SourceDocument], action: str
) -> None:
    run, allowed = _ACTIONS[action]
    document = factory()
    if Status.EXCLUDED in allowed:
        run(document)
    else:
        with pytest.raises(InvalidDocumentTransitionError, match="«excluded»"):
            run(document)


# ------------------------------------------------------------ invariantes


@pytest.mark.req("RF-IN-06")
@pytest.mark.parametrize(
    "changes",
    [
        {"status": Status.DISCARDED},
        {"discarded_as": OtherDocumentKind.UNKNOWN},
        {"kind": DocumentKind.OTHER},
        {"failure": FailureReason.INTERNAL},
        {"extraction": None},
        {"kind": DocumentKind.QUOTE},
        {"text_source": None},
        {"approved_at": NOW},
        {"status": Status.APPROVED},
        {"uploaded_at": NOW.replace(tzinfo=None)},
    ],
    ids=str,
)
def test_un_documento_en_revision_no_admite_estados_imposibles(changes: dict[str, object]) -> None:
    with pytest.raises(InvalidSourceDocumentError):
        replace(in_review(), **changes)  # type: ignore[arg-type]


@pytest.mark.req("RF-IN-06")
def test_otros_estados_imposibles() -> None:
    with pytest.raises(InvalidSourceDocumentError):
        replace(uploaded(), text_source=TextSource.PDF_TEXT)
    with pytest.raises(InvalidSourceDocumentError):
        replace(uploaded(), suspicious_content=SUSPICIOUS)
    with pytest.raises(InvalidSourceDocumentError):
        replace(read(), extraction=extraction())
    with pytest.raises(InvalidSourceDocumentError):
        replace(_approved(), approved_at=LATER.replace(tzinfo=None))


@pytest.mark.req("RN-08")
@pytest.mark.parametrize(
    ("factory", "changes"),
    [
        # Un excluido conserva una sola cosa del estado del que salió.
        (_excluded, {"failure": FailureReason.INTERNAL}),
        (_excluded, {"extraction": None}),
        (_excluded_failed, {"failure": None}),
        (_excluded_failed, {"discarded_as": OtherDocumentKind.UNKNOWN, "kind": DocumentKind.OTHER}),
        (_excluded_discarded, {"failure": FailureReason.INTERNAL}),
        (_excluded_discarded, {"discarded_as": None}),
        (_excluded_discarded, {"kind": DocumentKind.INVOICE}),
        (_excluded_discarded, {"text_source": None}),
        # Fuera de excluded, el motivo de fallo o de descarte va solo con su estado.
        (in_review, {"failure": FailureReason.INTERNAL}),
        (read, {"discarded_as": OtherDocumentKind.UNKNOWN, "kind": DocumentKind.OTHER}),
        (_discarded, {"failure": FailureReason.INTERNAL}),
        (_failed, {"failure": None}),
    ],
    ids=str,
)
def test_un_excluido_no_admite_estados_imposibles(
    factory: Callable[[], SourceDocument], changes: dict[str, object]
) -> None:
    with pytest.raises(InvalidSourceDocumentError):
        replace(factory(), **changes)  # type: ignore[arg-type]


@pytest.mark.req("RN-08")
def test_un_excluido_que_fallo_sin_leerse_no_tiene_texto() -> None:
    excluded = uploaded().fail(FailureReason.TOO_LARGE).exclude()
    assert excluded.text_source is None


@pytest.mark.req("RF-IN-01")
@pytest.mark.parametrize(
    "filename",
    [
        "",
        " factura.pdf",
        "factura.pdf ",
        "../factura.pdf",
        "c:\\factura.pdf",
        "fac\ntura.pdf",
        "a" * 256,
    ],
)
def test_nombre_de_fichero_no_valido(filename: str) -> None:
    with pytest.raises(InvalidSourceDocumentError):
        uploaded(filename)


@pytest.mark.req("RF-IN-01")
def test_nombre_de_fichero_con_tildes_y_espacios() -> None:
    assert uploaded("Factura nº 42 — Ruiz.pdf").filename == "Factura nº 42 — Ruiz.pdf"


# ------------------------------------------------------------ duplicados (RF-IN-07)


@pytest.mark.req("RF-IN-07")
def test_el_hash_es_el_sha256_de_los_bytes() -> None:
    content = b"%PDF-1.7 contenido"
    assert ContentHash.of(content) == ContentHash.of(content)
    assert ContentHash.of(content) != ContentHash.of(content + b" ")
    assert str(ContentHash.of(b"")) == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )


@pytest.mark.req("RF-IN-07")
@pytest.mark.parametrize(
    "value", ["", "abc", "E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855"]
)
def test_el_hash_solo_admite_la_forma_canonica(value: str) -> None:
    with pytest.raises(InvalidSourceDocumentError):
        ContentHash(value)


@pytest.mark.req("RF-IN-07")
def test_error_de_duplicado_dice_cuando_se_importo() -> None:
    existing = SourceDocumentId(uuid4())
    error = DuplicateDocumentError(existing, NOW)
    assert error.existing_id == existing
    assert error.uploaded_at == NOW
    assert str(error) == "Este PDF ya está importado el 23/11/2026."
    assert error.slug == "documento-duplicado"
