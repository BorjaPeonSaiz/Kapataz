"""De la salida del modelo a la extracción: restitución y nada calculado (ADR-030, RN-02)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from kapataz.application.interpretation.mapping import ExtractionMappingError, to_extraction
from kapataz.application.ports.pseudonymizer import AliasKind, AliasTable
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.documents.extraction import (
    MAX_LINES,
    MAX_SUBJECT_LENGTH,
    Confidence,
    DocumentKind,
    Extracted,
    ExtractionOrigin,
)
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.review import ReviewReasonCode, review_reasons
from kapataz.domain.documents.unit_price import UnitPrice
from tests.interpretation_support import (
    CUSTOMER_ADDRESS,
    CUSTOMER_NAME,
    CUSTOMER_NIF,
    PROFESSIONAL_NAME,
    PROFESSIONAL_NIF,
    extraction_output,
    f,
    line,
)

NOW = datetime(2026, 11, 24, 10, 0, tzinfo=UTC)


def _aliases() -> AliasTable:
    table = AliasTable()
    table.alias_for(AliasKind.PROFESSIONAL, PROFESSIONAL_NAME)
    table.alias_for(AliasKind.TAX_ID, PROFESSIONAL_NIF)
    table.alias_for(AliasKind.CUSTOMER, CUSTOMER_NAME)
    table.alias_for(AliasKind.TAX_ID, CUSTOMER_NIF)
    table.alias_for(AliasKind.ADDRESS, CUSTOMER_ADDRESS)
    return table


def _map(output=None, *, kind=DocumentKind.INVOICE, aliases=None):
    return to_extraction(
        output if output is not None else extraction_output(),
        kind=kind,
        aliases=aliases if aliases is not None else _aliases(),
        extraction_id=ExtractionId(uuid4()),
        created_at=NOW,
    )


@pytest.mark.req("RN-11")
@pytest.mark.req("RF-IN-03")
def test_los_seudonimos_se_restituyen_antes_de_guardar():
    extraction = _map()

    assert extraction.origin is ExtractionOrigin.MODEL
    assert extraction.issuer.name.value == PROFESSIONAL_NAME
    assert extraction.issuer.tax_id.value == PROFESSIONAL_NIF
    assert extraction.customer.name.value == CUSTOMER_NAME
    assert extraction.customer.tax_id.value == CUSTOMER_NIF
    assert extraction.customer.address.value == CUSTOMER_ADDRESS
    assert extraction.customer.name.confidence is Confidence.HIGH


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM05")
def test_llm05_seudonimo_desconocido():
    output = extraction_output(
        cliente={"nombre": f("[CLIENTE_7]"), "nif": f("[NIF_9]"), "domicilio": f()},
        lineas=[line("Material para [PERSONA_3]", "1", "ud", "1000.00", "1000.00")],
    )

    extraction = _map(output)

    # Ni se restituye ni se inventa: se queda tal cual y la revisión lo enseña.
    assert extraction.customer.name.value == "[CLIENTE_7]"
    assert extraction.customer.name.confidence is Confidence.LOW
    assert extraction.customer.tax_id.value is None
    assert extraction.customer.tax_id.confidence is Confidence.LOW
    assert extraction.lines[0].concept.value == "Material para [PERSONA_3]"
    assert extraction.lines[0].concept.confidence is Confidence.LOW


@pytest.mark.req("RN-02")
@pytest.mark.req("RF-IN-03")
def test_los_importes_llegan_como_decimal_tal_como_se_imprimen():
    extraction = _map()

    line_ = extraction.lines[1]
    assert line_.quantity.value == Quantity(Decimal(20))
    assert line_.unit_price.value == UnitPrice.of("10.00")
    assert line_.amount.value == Money(Decimal("200.00"))
    assert extraction.vat_breakdown[0].rate.value == Percentage(Decimal(21))
    assert extraction.total.value == Money(Decimal("1210.00"))
    assert isinstance(extraction.total.value.amount, Decimal)
    assert extraction.issue_date.value == date(2026, 3, 12)
    assert extraction.reverse_charge.value is False


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RN-02")
def test_un_total_que_no_cuadra_se_guarda_impreso_y_lo_senala_el_dominio():
    extraction = _map(extraction_output(total=f("1300.00")))

    assert extraction.total.value == Money(Decimal("1300.00"))
    reasons = review_reasons(extraction)
    total = next(r for r in reasons if r.code is ReviewReasonCode.TOTAL_MISMATCH)
    assert total.printed == Money(Decimal("1300.00"))
    # Lo esperado lo calcula el dominio con Decimal, no el modelo.
    assert total.expected == Money(Decimal("1210.00"))


@pytest.mark.req("RF-IN-05")
def test_una_factura_sin_nif_del_cliente_va_a_revision():
    output = extraction_output(
        cliente={"nombre": f("[CLIENTE_1]"), "nif": f(), "domicilio": f("[DIRECCION_1]")}
    )

    reasons = {reason.code for reason in review_reasons(_map(output))}

    assert ReviewReasonCode.MISSING_CUSTOMER_TAX_ID in reasons


@pytest.mark.req("RF-IN-04")
def test_un_valor_imposible_en_el_dominio_queda_vacio_y_con_confianza_baja():
    output = extraction_output(
        fecha=f("2026-02-30"),
        lineas=[line("Cable", "0", "m", "10.00", "0.00"), line("Caja", "1", "ud", "5.00", "5.00")],
        desglose_iva=[{"tipo": f("210"), "base": f("5.00"), "cuota": f("1.05")}],
        total=f("99999999999.00"),
    )

    extraction = _map(output)

    assert extraction.issue_date.value is None
    assert extraction.issue_date.confidence is Confidence.LOW
    assert extraction.lines[0].quantity.value is None
    assert extraction.lines[0].quantity.confidence is Confidence.LOW
    assert extraction.vat_breakdown[0].rate.value is None
    assert extraction.total.value is None
    assert extraction.total.confidence is Confidence.LOW


@pytest.mark.req("RF-IN-04")
def test_un_dato_que_no_esta_impreso_queda_vacio_con_su_confianza():
    extraction = _map(extraction_output(vencimiento=f("", "baja")))

    assert extraction.due_date.value is None
    assert extraction.due_date.confidence is Confidence.LOW
    assert extraction.withholding_rate.value is None
    assert extraction.withholding_rate.confidence is Confidence.HIGH


@pytest.mark.req("RF-IN-03")
def test_el_nif_se_normaliza_sin_separadores():
    aliases = AliasTable()
    output = extraction_output(
        emisor={"nombre": f("Emisor"), "nif": f("b-1234567.4"), "domicilio": f()},
    )

    extraction = _map(output, aliases=aliases)

    assert extraction.issuer.tax_id.value == "B12345674"


@pytest.mark.req("RF-IN-03")
def test_cada_clase_solo_guarda_su_fecha_propia():
    output = extraction_output(valido_hasta=f("2026-04-12"), vencimiento=f("2026-04-30"))

    invoice = _map(output, kind=DocumentKind.INVOICE)
    quote = _map(output, kind=DocumentKind.QUOTE)

    assert invoice.valid_until.value is None
    assert invoice.due_date.value == date(2026, 4, 30)
    assert quote.valid_until.value == date(2026, 4, 12)
    assert quote.due_date.value is None
    with pytest.raises(ExtractionMappingError):
        _map(output, kind=DocumentKind.OTHER)


@pytest.mark.req("RF-IN-03")
def test_las_lineas_y_filas_vacias_se_quitan_y_las_filas_repetidas_se_juntan():
    empty_line = line("", "", "", "", "")
    output = extraction_output(
        lineas=[line("Cuadro", "1", "ud", "800.00", "800.00"), empty_line],
        desglose_iva=[
            {"tipo": f("21"), "base": f("600.00"), "cuota": f("126.00")},
            {"tipo": f(), "base": f(), "cuota": f()},
            {"tipo": f("21"), "base": f("400.00"), "cuota": f("84.00")},
        ],
    )

    extraction = _map(output)

    assert len(extraction.lines) == 1
    [row] = extraction.vat_breakdown
    assert row.base.value == Money(Decimal("1000.00"))
    assert row.amount.value == Money(Decimal("210.00"))
    assert row.base.confidence is Confidence.LOW


@pytest.mark.req("RF-IN-03")
@pytest.mark.owasp("LLM10")
def test_demasiadas_lineas_no_caben_en_una_extraccion():
    output = extraction_output(
        lineas=[line(f"Línea {i}", "1", "ud", "1.00", "1.00") for i in range(MAX_LINES + 1)]
    )

    with pytest.raises(ExtractionMappingError):
        _map(output)


@pytest.mark.req("RF-IN-03")
def test_los_textos_partidos_en_lineas_se_unen_con_espacios():
    output = extraction_output(
        lineas=[line("Cuadro eléctrico\n  con diferencial ", "1", "ud", "1000.00", "1000.00")]
    )

    assert _map(output).lines[0].concept.value == "Cuadro eléctrico con diferencial"


# ------------------------------------------------------------ asunto del trabajo


@pytest.mark.req("RF-IN-03")
@pytest.mark.req("RF-IN-04")
def test_el_asunto_impreso_se_lee_con_su_confianza():
    extraction = _map(extraction_output(asunto=f("Reforma eléctrica de cocina", "media")))

    assert extraction.subject is not None
    assert extraction.subject.value == "Reforma eléctrica de cocina"
    assert extraction.subject.confidence is Confidence.MEDIUM


@pytest.mark.req("RF-IN-03")
@pytest.mark.req("RF-IN-04")
def test_el_asunto_no_impreso_queda_leido_y_vacio_con_su_confianza():
    # Leído y vacío no es «sin leer» (``subject`` None): el modelo ya lo buscó.
    absent = _map(extraction_output(asunto=f()))
    unsure = _map(extraction_output(asunto=f("", "baja")))

    assert absent.subject == Extracted(None, Confidence.HIGH)
    assert unsure.subject == Extracted(None, Confidence.LOW)


@pytest.mark.req("RF-IN-03")
def test_el_asunto_en_dos_renglones_llega_normalizado():
    output = extraction_output(asunto=f("  Reforma integral\n  de local\tcomercial "))

    assert _map(output).subject == Extracted("Reforma integral de local comercial", Confidence.HIGH)


@pytest.mark.req("RF-IN-03")
@pytest.mark.req("RF-IN-04")
@pytest.mark.parametrize(
    "printed",
    [
        "Reforma " + "muy " * MAX_SUBJECT_LENGTH,
        "Reforma de baño\x00",
        "Reforma \x1b[31mde baño",
    ],
    ids=["demasiado_largo", "nul", "escape_de_terminal"],
)
def test_un_asunto_que_no_cabe_en_el_dominio_no_hace_fallar_la_extraccion(printed):
    extraction = _map(extraction_output(asunto=f(printed)))

    # Ni se recorta ni se limpia: vacío y con confianza baja, para que lo mire el usuario.
    assert extraction.subject == Extracted(None, Confidence.LOW)
    assert extraction.total.value == Money(Decimal("1210.00"))
    low = {r.field for r in review_reasons(extraction) if r.code is ReviewReasonCode.LOW_CONFIDENCE}
    assert low == {"subject"}


@pytest.mark.req("RN-11")
@pytest.mark.req("RF-IN-03")
def test_los_seudonimos_del_asunto_se_restituyen():
    output = extraction_output(asunto=f("Reforma del local de [CLIENTE_1] en [DIRECCION_1]"))

    extraction = _map(output)

    assert extraction.subject == Extracted(
        f"Reforma del local de {CUSTOMER_NAME} en {CUSTOMER_ADDRESS}", Confidence.HIGH
    )


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM05")
def test_llm05_seudonimo_desconocido_en_el_asunto():
    extraction = _map(extraction_output(asunto=f("Obra de [PERSONA_4]")))

    assert extraction.subject == Extracted("Obra de [PERSONA_4]", Confidence.LOW)


@pytest.mark.req("RF-IN-03")
def test_el_asunto_restituido_que_pasa_del_limite_queda_para_revisar():
    # El seudónimo es corto; el dato real puede alargarlo por encima de 200.
    aliases = _aliases()
    long_address = "Calle " + "Larga " * 40
    label = aliases.alias_for(AliasKind.ADDRESS, long_address.strip())
    output = extraction_output(asunto=f(f"Reforma en {label}"))

    assert len(f"Reforma en {label}") < MAX_SUBJECT_LENGTH
    assert _map(output, aliases=aliases).subject == Extracted(None, Confidence.LOW)


# ---------------------------------------------------------------- documentos de proveedor


@pytest.mark.req("RF-IN-03")
def test_en_uno_de_proveedor_se_guardan_la_referencia_y_los_cuatro_decimales():
    output = extraction_output(
        lineas=[line("Cable", "1000", "m", "0.1234", "123.40", referencia=f("CAB-25", "media"))]
    )

    (own,) = _map(output).lines
    (bought,) = _map(output, kind=DocumentKind.SUPPLIER_INVOICE).lines

    assert bought.unit_price == Extracted(UnitPrice.of("0.1234"), Confidence.HIGH)
    assert bought.item_reference == Extracted("CAB-25", Confidence.MEDIUM)
    # En uno propio no cabe en el histórico: queda vacío, para que se mire.
    assert own.unit_price == Extracted(None, Confidence.LOW)
    assert own.item_reference is None


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize(
    ("kind", "has_validity", "has_due_date"),
    [
        (DocumentKind.SUPPLIER_INVOICE, False, True),
        (DocumentKind.SUPPLIER_DELIVERY_NOTE, False, False),
        (DocumentKind.SUPPLIER_OFFER, True, False),
    ],
)
def test_cada_clase_de_proveedor_guarda_solo_sus_fechas(kind, has_validity, has_due_date):
    output = extraction_output(valido_hasta=f("2026-04-12"), vencimiento=f("2026-05-12"))

    extraction = _map(output, kind=kind)

    assert extraction.valid_until.is_present is has_validity
    assert extraction.due_date.is_present is has_due_date
