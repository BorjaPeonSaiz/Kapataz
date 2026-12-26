"""Documentos de un proveedor: emisor dudoso, revisión y compra (RN-14, RN-16, ADR-036)."""

from collections.abc import Callable
from dataclasses import replace
from uuid import uuid4

import pytest

from kapataz.domain.billing.money import Money
from kapataz.domain.documents.errors import (
    ApprovalBlockedError,
    InvalidDocumentTransitionError,
    InvalidExtractionError,
    InvalidHistoricalDocumentError,
)
from kapataz.domain.documents.extraction import DocumentKind, Extraction
from kapataz.domain.documents.issuer import IssuerDoubt
from kapataz.domain.documents.review import ReviewReasonCode, review_reasons
from kapataz.domain.documents.source_document import (
    DocumentStatus,
    OtherDocumentKind,
    SourceDocument,
)
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.purchases.confirmation import purchase_from
from kapataz.domain.purchases.errors import InvalidPurchaseError
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import PurchaseDocument, PurchaseKind
from tests.unit.domain.document_factories import (
    CUSTOMER_ID,
    ISSUER,
    LATER,
    PROFESSIONAL,
    SUPPLIER,
    SUPPLIER_NIF,
    TENANT,
    corrected,
    ext_line,
    extraction,
    in_review,
    none,
    ok,
    party,
    read,
    supplier_extraction,
    vat_row,
)

SUPPLIER_KINDS = [kind for kind in DocumentKind if kind.is_supplier]


def _purchase(source: Extraction) -> PurchaseDocument:
    document = in_review(source)
    approved, confirmed = document.confirm(at=LATER)
    return purchase_from(
        confirmed,
        purchase_id=PurchaseDocumentId(uuid4()),
        tenant_id=TENANT,
        source_document_id=approved.id,
        supplier_id=SupplierId(uuid4()),
        approved_at=LATER,
    )


def _codes(source: Extraction) -> set[ReviewReasonCode]:
    return {reason.code for reason in review_reasons(source)}


# ---------------------------------------------------------------- emisor dudoso


@pytest.mark.req("RN-14")
@pytest.mark.parametrize("kind", SUPPLIER_KINDS)
def test_un_documento_de_un_proveedor_dirigido_a_mi_queda_listo(kind: DocumentKind) -> None:
    document = in_review(supplier_extraction(kind))
    assert (document.status, document.issuer_doubt) == (DocumentStatus.READY, None)


@pytest.mark.req("RN-14")
@pytest.mark.parametrize(
    ("build", "doubt"),
    [
        (lambda: supplier_extraction(issuer=ISSUER), IssuerDoubt.ISSUER_IS_PROFESSIONAL),
        (
            lambda: supplier_extraction(issuer=party("Suministros", None)),
            IssuerDoubt.ISSUER_TAX_ID_MISSING,
        ),
        (
            lambda: supplier_extraction(issuer=party("Suministros", "B00000000")),
            IssuerDoubt.ISSUER_TAX_ID_NOT_VALID,
        ),
        (
            lambda: supplier_extraction(customer=party()),
            IssuerDoubt.RECIPIENT_IS_NOT_PROFESSIONAL,
        ),
        # La factura de un proveedor que el clasificador ha dado por propia.
        (
            lambda: replace(extraction(customer=ISSUER), issuer=SUPPLIER),
            IssuerDoubt.ISSUER_IS_NOT_PROFESSIONAL,
        ),
        # S9b-18: un documento «mío» dirigido a mí.
        (lambda: extraction(customer=ISSUER), IssuerDoubt.RECIPIENT_IS_PROFESSIONAL),
    ],
)
def test_un_emisor_que_no_casa_bloquea_la_aprobacion(
    build: Callable[[], Extraction], doubt: IssuerDoubt
) -> None:
    document = in_review(build())

    assert (document.status, document.issuer_doubt) == (DocumentStatus.NEEDS_REVIEW, doubt)
    assert document.review_reasons[0].code is ReviewReasonCode.UNCERTAIN_ISSUER
    # No se puede aceptar: hay que elegir la clase.
    with pytest.raises(ApprovalBlockedError):
        document.confirm(acknowledged=frozenset(ReviewReasonCode), at=LATER)


@pytest.mark.req("RN-14")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.SUPPLIER_INVOICE])
def test_sin_nif_en_mis_datos_todo_documento_es_dudoso(kind: DocumentKind) -> None:
    source = supplier_extraction(kind) if kind.is_supplier else extraction(kind=kind)
    document = read().record_extraction(source, professional_tax_id=None)
    assert document.issuer_doubt is IssuerDoubt.NO_PROFESSIONAL_TAX_ID


@pytest.mark.req("RN-14")
def test_un_proveedor_de_otro_pais_de_la_ue_no_es_dudoso() -> None:
    document = in_review(supplier_extraction(issuer=party("Fournitures", "FR12345678901")))
    assert document.status is DocumentStatus.READY


def _doubtful() -> SourceDocument:
    return in_review(replace(extraction(customer=ISSUER), issuer=SUPPLIER))


@pytest.mark.req("RN-14")
def test_corregir_otro_campo_no_resuelve_la_duda_y_elegir_la_clase_si() -> None:
    document = _doubtful()
    assert document.extraction is not None

    other_field = document.correct(
        corrected(document.extraction, number=ok("F-9")), professional_tax_id=PROFESSIONAL
    )
    assert other_field.issuer_doubt is IssuerDoubt.ISSUER_IS_NOT_PROFESSIONAL

    chosen = other_field.correct(
        corrected(document.extraction, kind=DocumentKind.SUPPLIER_INVOICE),
        professional_tax_id=PROFESSIONAL,
        kind_chosen=True,
    )
    assert (chosen.kind, chosen.status) == (DocumentKind.SUPPLIER_INVOICE, DocumentStatus.READY)

    # También si el usuario insiste en la clase que tenía: manda él.
    kept = document.correct(
        corrected(document.extraction), professional_tax_id=PROFESSIONAL, kind_chosen=True
    )
    assert (kept.kind, kept.status) == (DocumentKind.INVOICE, DocumentStatus.READY)
    # Una corrección posterior conserva lo elegido.
    again = kept.correct(corrected(document.extraction), professional_tax_id=PROFESSIONAL)
    assert (again.kind_chosen, again.issuer_doubt) == (True, None)


@pytest.mark.req("RN-14")
def test_la_duda_desaparece_si_se_corrige_el_nif_del_emisor() -> None:
    document = in_review(replace(extraction(), issuer=party("Electricidad Ejemplo", None)))
    assert document.issuer_doubt is IssuerDoubt.ISSUER_TAX_ID_MISSING

    fixed = document.correct(corrected(extraction()), professional_tax_id=PROFESSIONAL)

    assert (fixed.status, fixed.issuer_doubt, fixed.kind_chosen) == (
        DocumentStatus.READY,
        None,
        False,
    )


@pytest.mark.req("RN-14")
def test_la_clase_no_cambia_sin_que_la_elija_el_usuario() -> None:
    document = in_review()
    with pytest.raises(InvalidDocumentTransitionError):
        document.correct(supplier_extraction(), professional_tax_id=PROFESSIONAL)


@pytest.mark.req("RN-14")
def test_un_descartado_rescatado_como_compra_no_es_dudoso() -> None:
    rescued = (
        read()
        .discard_as_other(OtherDocumentKind.UNKNOWN)
        .reclassify(DocumentKind.SUPPLIER_DELIVERY_NOTE)
    )
    document = rescued.record_extraction(
        supplier_extraction(DocumentKind.SUPPLIER_DELIVERY_NOTE),
        professional_tax_id=PROFESSIONAL,
    )
    assert (document.status, document.issuer_doubt) == (DocumentStatus.READY, None)


@pytest.mark.req("RN-14")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_rescatar_como_propio_no_convierte_una_compra_en_venta(kind: DocumentKind) -> None:
    # S9b-17: al rescatarlo aún no se ha leído el NIF del emisor.
    rescued = read().discard_as_other(OtherDocumentKind.UNKNOWN).reclassify(kind)
    document = rescued.record_extraction(
        replace(extraction(kind=kind, customer=ISSUER), issuer=SUPPLIER),
        professional_tax_id=PROFESSIONAL,
    )
    assert (document.status, document.issuer_doubt) == (
        DocumentStatus.NEEDS_REVIEW,
        IssuerDoubt.ISSUER_IS_NOT_PROFESSIONAL,
    )
    with pytest.raises(ApprovalBlockedError):
        document.confirm(acknowledged=frozenset(ReviewReasonCode), at=LATER)


@pytest.mark.req("RN-14")
def test_la_duda_se_compara_otra_vez_con_mis_datos() -> None:
    # S9b-19: el NIF del profesional cambia después de leer el documento.
    ready = in_review()
    without = ready.with_issuer_checked(None)
    assert (without.status, without.issuer_doubt) == (
        DocumentStatus.NEEDS_REVIEW,
        IssuerDoubt.NO_PROFESSIONAL_TAX_ID,
    )
    assert without.with_issuer_checked(PROFESSIONAL) == ready
    # La clase elegida en la revisión y lo aprobado no se tocan.
    chosen = ready.correct(
        corrected(extraction()), professional_tax_id=PROFESSIONAL, kind_chosen=True
    )
    approved, _ = ready.confirm(at=LATER)
    assert chosen.with_issuer_checked(None) == chosen
    assert approved.with_issuer_checked(None) == approved


@pytest.mark.req("RN-14")
@pytest.mark.req("RF-IN-05")
def test_un_nif_iva_espanol_vale_como_el_nif_del_emisor_y_del_destinatario() -> None:
    # R9b-19: los proveedores imprimen su NIF y el del cliente con el prefijo de la UE.
    document = in_review(
        supplier_extraction(
            issuer=party("Suministros Ejemplo", f"ES{SUPPLIER_NIF}"),
            customer=party("Electricidad Ejemplo", f"ES{PROFESSIONAL.value}"),
        )
    )
    assert document.review_reasons == ()
    assert document.quick_confirm


@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RF-CM-02")
def test_una_compra_sin_nif_del_proveedor_no_se_confirma_rapido() -> None:
    # S9b-23: crearía o enlazaría un proveedor solo por el nombre.
    source = supplier_extraction(issuer=party("Suministros", None))
    chosen = in_review(source).correct(
        corrected(source), professional_tax_id=PROFESSIONAL, kind_chosen=True
    )
    assert (chosen.status, chosen.quick_confirm) == (DocumentStatus.READY, False)


# ---------------------------------------------------------------- lo que se exige a cada clase


@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize("kind", [DocumentKind.SUPPLIER_DELIVERY_NOTE, DocumentKind.SUPPLIER_OFFER])
def test_un_albaran_o_una_oferta_pueden_ir_sin_valorar(kind: DocumentKind) -> None:
    unpriced = supplier_extraction(
        kind,
        number=none(),
        lines=(ext_line("Cable 2,5 mm", "100", None, None, rate=None, unit="m"),),
        vat_breakdown=(),
        total=none(),
        amount_due=none(),
    )
    assert _codes(unpriced) == set()
    purchase = _purchase(unpriced)
    assert (purchase.number, purchase.printed_total, purchase.lines[0].amount) == (None, None, None)


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RN-16")
@pytest.mark.parametrize(
    "changes",
    [
        {"number": none()},
        {"vat_breakdown": ()},
        {"total": none()},
        {"lines": (ext_line("Portes", None, None, None),)},
        {"issuer": party(None, "A58818501")},
    ],
    ids=["numero", "desglose", "total", "importe", "proveedor"],
)
def test_a_una_factura_de_compra_no_le_falta_nada_de_lo_que_suma(
    changes: dict[str, object],
) -> None:
    source = replace(supplier_extraction(), **changes)  # type: ignore[arg-type]
    assert ReviewReasonCode.MISSING_DATA in _codes(source)


@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize(
    "unit_price", ["-1.20", "1.20"], ids=["precio-negativo", "precio-positivo"]
)
def test_un_abono_cuadra_con_el_precio_impreso_de_las_dos_formas(unit_price: str) -> None:
    credit = supplier_extraction(
        lines=(ext_line("Devolución de cable", "20", unit_price, "-24.00", unit="m"),),
        vat_breakdown=(vat_row("21", "-24.00", "-5.04"),),
        total=ok(Money.of("-29.04")),
        amount_due=ok(Money.of("-29.04")),
    )
    assert _codes(credit) == set()
    assert _purchase(credit).total_amount == Money.of("-29.04")


# ---------------------------------------------------------------- precio y referencia


@pytest.mark.req("RF-IN-03")
def test_solo_un_proveedor_lleva_cuatro_decimales_y_referencias() -> None:
    lines = (ext_line("Cable", "1000", "0.1234", "123.40", unit="m", reference=ok("CAB-25")),)
    purchase = _purchase(
        supplier_extraction(
            lines=lines,
            vat_breakdown=(vat_row("21", "123.40", "25.91"),),
            total=ok(Money.of("149.31")),
            amount_due=ok(Money.of("149.31")),
        )
    )
    assert purchase.lines[0].unit_price == UnitPrice.of("0.1234")
    assert purchase.lines[0].item_reference == "CAB-25"

    with pytest.raises(InvalidExtractionError, match="dos decimales"):
        extraction(lines=(ext_line("Cable", "1000", "0.1234", "123.40"),))
    with pytest.raises(InvalidExtractionError, match="referencias"):
        extraction(lines=(ext_line("Cable", "1", "10.00", "10.00", reference=ok("CAB-25")),))


# ---------------------------------------------------------------- de la extracción a la compra


@pytest.mark.req("RF-CM-01")
@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (DocumentKind.SUPPLIER_INVOICE, PurchaseKind.INVOICE),
        (DocumentKind.SUPPLIER_DELIVERY_NOTE, PurchaseKind.DELIVERY_NOTE),
        (DocumentKind.SUPPLIER_OFFER, PurchaseKind.OFFER),
    ],
)
def test_cada_clase_de_proveedor_da_su_clase_de_compra(
    kind: DocumentKind, expected: PurchaseKind
) -> None:
    purchase = _purchase(supplier_extraction(kind))
    assert purchase.kind is expected
    assert (len(purchase.lines), purchase.printed_total) == (2, Money.of("1210.00"))


@pytest.mark.req("RN-02")
@pytest.mark.req("RN-16")
def test_el_importe_que_no_imprime_una_factura_lo_calcula_el_dominio() -> None:
    lines = (
        ext_line("Cuadro eléctrico", "1", "800.00", None),
        ext_line("Cableado", "20", "10.00", "200.00", unit="m"),
    )
    assert _purchase(supplier_extraction(lines=lines)).lines[0].amount == Money.of("800.00")
    # En un albarán se queda como está: no suma en lo comprado.
    note = supplier_extraction(DocumentKind.SUPPLIER_DELIVERY_NOTE, lines=lines)
    assert _purchase(note).lines[0].amount is None


@pytest.mark.req("RN-14")
def test_una_venta_no_se_convierte_en_compra_ni_al_reves() -> None:
    with pytest.raises(InvalidPurchaseError):
        _purchase(extraction())
    with pytest.raises(InvalidHistoricalDocumentError):
        in_review(supplier_extraction()).approve(
            historical_id=uuid4(), customer_id=CUSTOMER_ID, at=LATER
        )
