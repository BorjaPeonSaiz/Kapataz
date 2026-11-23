"""Histórico importado: solo lectura, sin serie ni registro, y traducción del total.

RF-IN-09, RN-F-08 y ADR-017.
"""

import dataclasses
from dataclasses import FrozenInstanceError, replace
from datetime import date
from uuid import uuid4

import pytest

from kapataz.domain.documents.errors import InvalidHistoricalDocumentError
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.historical import (
    HistoricalInvoice,
    HistoricalLine,
    HistoricalParty,
    HistoricalQuote,
    HistoricalShare,
    HistoricalVatRow,
    historical_from,
)
from kapataz.domain.documents.ids import SourceDocumentId
from tests.unit.domain.document_factories import (
    CUSTOMER_ID,
    LATER,
    TENANT,
    ext_line,
    extraction,
    money,
    ok,
    party,
    pct,
    vat_row,
)

SOURCE = SourceDocumentId(uuid4())


def _historical(**changes: object) -> HistoricalInvoice | HistoricalQuote:
    return historical_from(
        extraction(**changes),  # type: ignore[arg-type]
        historical_id=uuid4(),
        tenant_id=TENANT,
        source_document_id=SOURCE,
        customer_id=CUSTOMER_ID,
        approved_at=LATER,
    )


def _invoice(**changes: object) -> HistoricalInvoice:
    historical = _historical(**changes)
    assert isinstance(historical, HistoricalInvoice)
    return historical


# ------------------------------------------------------------ traducción del total


@pytest.mark.req("RF-IN-09")
def test_importes_derivados_como_en_las_facturas_emitidas() -> None:
    # Base 1.000, IVA 210, IRPF 1 % (10) y garantía 5 % (50): el total impreso
    # es base + cuota − IRPF = 1.200 y el líquido, 1.150 (ADR-020, decisión 4).
    invoice = _invoice(
        withholding=("1", "10.00"), guarantee=("5", "50.00"), total="1200.00", amount_due="1150.00"
    )
    assert invoice.base == money("1000.00")
    assert invoice.tax == money("210.00")
    assert invoice.total_amount == money("1210.00")
    assert invoice.withholding_amount == money("10.00")
    assert invoice.guarantee_amount == money("50.00")
    assert invoice.collectible == money("1200.00")
    assert invoice.amount_due == money("1150.00")
    assert invoice.printed_total == invoice.collectible
    assert invoice.printed_amount_due == invoice.amount_due
    assert invoice.matches_printed_total


@pytest.mark.req("RF-IN-09")
def test_total_aceptado_que_no_cuadra_se_conserva_impreso() -> None:
    invoice = _invoice(total="1300.00")
    assert invoice.printed_total == money("1300.00")
    assert invoice.collectible == money("1210.00")
    assert not invoice.matches_printed_total


@pytest.mark.req("RF-IN-09")
def test_varios_tipos_e_inversion_se_conservan_por_filas() -> None:
    lines = (
        ext_line("Obra", "1", "1000.00", "1000.00", rate=None),
        ext_line("Mueble", "1", "100.00", "100.00", rate="21"),
    )
    rows = (vat_row(None, "1000.00", "0.00"), vat_row("21", "100.00", "21.00"))
    invoice = _invoice(lines=lines, rows=rows, reverse_charge=True, total="1121.00")
    assert invoice.reverse_charge
    assert invoice.vat_breakdown == (
        HistoricalVatRow(None, money("1000.00"), money("0.00")),
        HistoricalVatRow(pct("21"), money("100.00"), money("21.00")),
    )
    assert invoice.base == money("1100.00")
    assert invoice.tax == money("21.00")


@pytest.mark.req("RF-IN-09")
def test_lineas_impresas_y_calculadas() -> None:
    lines = (
        ext_line("Cuadro eléctrico", "1", "800.00", None),
        ext_line("Partida alzada", None, None, "200.00", unit=None),
    )
    invoice = _invoice(lines=lines)
    assert invoice.lines == (
        HistoricalLine(
            description="Cuadro eléctrico",
            quantity=lines[0].quantity.value,
            unit="ud",
            unit_price=money("800.00"),
            discount=None,
            amount=money("800.00"),
            vat_rate=pct("21"),
        ),
        HistoricalLine(
            description="Partida alzada",
            quantity=None,
            unit=None,
            unit_price=None,
            discount=None,
            amount=money("200.00"),
            vat_rate=pct("21"),
        ),
    )


@pytest.mark.req("RF-IN-09")
def test_partes_tal_como_figuran() -> None:
    invoice = _invoice(customer=party(tax_id="B12345675", address=None))
    assert invoice.customer == HistoricalParty("Construcciones Ruiz", "B12345675", None)
    assert invoice.customer.valid_tax_id is None
    assert invoice.issuer is not None
    assert invoice.issuer.valid_tax_id is not None
    assert HistoricalParty("X", None, None).valid_tax_id is None
    no_issuer = historical_from(
        replace(extraction(), issuer=party(name=None)),
        historical_id=uuid4(),
        tenant_id=TENANT,
        source_document_id=SOURCE,
        customer_id=CUSTOMER_ID,
        approved_at=LATER,
    )
    assert no_issuer.issuer is None


@pytest.mark.req("RF-IN-09")
def test_fechas_de_factura_y_de_presupuesto() -> None:
    invoice = historical_from(
        replace(extraction(), due_date=ok(date(2025, 4, 14))),
        historical_id=uuid4(),
        tenant_id=TENANT,
        source_document_id=SOURCE,
        customer_id=CUSTOMER_ID,
        approved_at=LATER,
    )
    assert isinstance(invoice, HistoricalInvoice)
    assert invoice.due_date == date(2025, 4, 14)
    quote = _historical(kind=DocumentKind.QUOTE)
    assert isinstance(quote, HistoricalQuote)
    assert quote.valid_until is None


# ------------------------------------------------------------ solo lectura y separado (RN-F-08)


@pytest.mark.req("RF-IN-09")
def test_el_historico_es_inmutable() -> None:
    invoice = _invoice()
    with pytest.raises(FrozenInstanceError):
        invoice.number = "F-2025-0100"  # type: ignore[misc]


@pytest.mark.req("RN-F-08")
@pytest.mark.parametrize("cls", [HistoricalInvoice, HistoricalQuote])
def test_sin_serie_contador_estado_ni_registro(cls: type) -> None:
    names = {field.name for field in dataclasses.fields(cls)}
    assert not names & {"series", "status", "billing_record_id", "invoice_type", "record"}
    # Ningún método público devuelve otro histórico: no hay forma de modificarlo.
    methods = {
        name for name, value in vars(cls).items() if callable(value) and not name.startswith("_")
    }
    assert methods == set()


@pytest.mark.req("RN-F-08")
def test_el_numero_impreso_no_es_de_ninguna_serie() -> None:
    # «F-2025-0099» no se interpreta como serie F de la app: es texto impreso.
    invoice = _invoice(number="F-2025-0099")
    assert invoice.number == "F-2025-0099"


# ------------------------------------------------------------ invariantes


@pytest.mark.req("RF-IN-09")
@pytest.mark.parametrize(
    "changes",
    [
        {"lines": ()},
        {"vat_breakdown": ()},
        {
            "vat_breakdown": (
                HistoricalVatRow(pct("21"), money("1.00"), money("0.21")),
                HistoricalVatRow(pct("21"), money("2.00"), money("0.42")),
            ),
        },
        {"approved_at": LATER.replace(tzinfo=None)},
        {"number": " "},
    ],
    ids=str,
)
def test_estados_imposibles_del_historico(changes: dict[str, object]) -> None:
    with pytest.raises(InvalidHistoricalDocumentError):
        replace(_invoice(), **changes)  # type: ignore[arg-type]


@pytest.mark.req("RF-IN-09")
def test_textos_del_historico() -> None:
    with pytest.raises(InvalidHistoricalDocumentError):
        HistoricalParty(" ", None, None)
    with pytest.raises(InvalidHistoricalDocumentError):
        HistoricalParty("X", None, "")
    with pytest.raises(InvalidHistoricalDocumentError):
        HistoricalParty("X", "b-1", None)
    line = _invoice().lines[0]
    with pytest.raises(InvalidHistoricalDocumentError):
        replace(line, unit=" m")
    assert HistoricalShare(None, money("10.00")).rate is None


@pytest.mark.req("RF-IN-09")
@pytest.mark.parametrize(
    "changes",
    [
        {"number": None},
        {"issue_date": None},
        {"total": None},
        {"customer": party(name=None)},
        {"lines": (ext_line(None, "1", "1.00", "1.00"),)},
        {"lines": (ext_line("Cable", None, None, None),)},
        {"rows": (vat_row("21", None, "210.00"),)},
        {"rows": (vat_row("21", "1000.00", None),)},
        {"withholding": ("15", None)},
        {"guarantee": ("5", None)},
    ],
    ids=str,
)
def test_sin_un_dato_obligatorio_no_hay_historico(changes: dict[str, object]) -> None:
    # Lo impide SourceDocument.approve con «falta_dato»; aquí se comprueba que
    # el histórico tampoco se deja construir a medias.
    with pytest.raises(InvalidHistoricalDocumentError, match=r"Falta|retención"):
        _historical(**changes)
