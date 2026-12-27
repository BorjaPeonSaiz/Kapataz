"""Marcadores de cifras y comprobación de importes mientras llega el texto (RN-02, RF-CO-02)."""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.application.agent.figures import (
    CLOSE,
    OPEN,
    UNAVAILABLE_FIGURE,
    UNVERIFIED_FIGURE,
    FigureBook,
    FigureGuard,
    amounts_in,
    format_figure,
    parse_amount,
    prices_in,
    user_amounts,
)
from kapataz.domain.billing.money import MAX_ABS_AMOUNT, Money
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.money_format import format_euros

pytestmark = [pytest.mark.req("RN-02"), pytest.mark.req("RF-CO-02")]

TOTAL = f"{OPEN}r1.total{CLOSE}"
TEXTS = (
    "Te debe 999,99 € y nada más.",
    "Pago de 300 euros hoy.",
    "Son € 1.234,50 en total.",
    f"Total {TOTAL} €, y 1.210,00 € copiados, y 12 eur.",
    f"Total {TOTAL} y {OPEN}r9.inventado{CLOSE}.",
    "En 2025 hiciste 12 facturas por 45,10 EUR.",
    "Precio 1.000 €",
    # Sin moneda (S6-08): con forma de importe, o cantidades, fechas e identificadores.
    "Te debe 1.234,56 y además 1.210,00 de la otra.",
    "Son 2,50 horas y 12,75 m2 el 08.12.2026, factura FK-2026-0001.",
    "NIF 12.345.678-Z, pagado 1234.56 y 12.500 en total; IVA 21,00 %.",
    "EUR 1.234,50 y 1234.5 euros y -45,10 de abono.",
    # En inglés y con un decimal (S6-R-05), y lo que se les parece sin serlo.
    "Sale a 1,234.56 y a 1234,5; 12,500 y 1,500 € no cuadran, ni -1,234.56.",
    # Con cuatro decimales, como un precio de compra (RF-CM-04).
    "El metro a 0,1234 €, a 0,1235 y a 1.234,5678 euros; 0.1234 en inglés.",
    "Del 1.12.2026 al 8/12/2026, FK-2026-0001, NIF 12.345.678-Z, 2,5 horas y v2.13.0.",
)


def _book() -> FigureBook:
    book = FigureBook()
    book.register("r1", ["total"], Money.of("1210.00"))
    return book


def _guarded(chunks: list[str]) -> tuple[str, FigureGuard]:
    guard = FigureGuard(_book())
    shown = "".join(guard.feed(chunk) for chunk in chunks) + guard.flush()
    return shown, guard


def test_formato_espanol():
    # Como Intl.NumberFormat("es-ES") del frontend: millares desde cinco cifras (R6-01).
    assert format_euros(Money.of("1234.5")) == "1234,50 €"
    assert format_euros(Money.of("12345.6")) == "12.345,60 €"
    assert format_euros(Money.of("-0.5")) == "-0,50 €"
    assert parse_amount("1.234,56") == Decimal("1234.56")
    assert parse_amount("1.000") == Decimal(1000)
    # En inglés, si no hay duda; con solo comas, como lo lee el usuario (S6-R-05).
    assert parse_amount("1,234.56") == Decimal("1234.56")
    assert parse_amount("-1,234,567.8") == Decimal("-1234567.8")
    assert parse_amount("1234,5") == Decimal("1234.5")
    assert parse_amount("12,500") == Decimal("12.5")
    assert amounts_in("Fueron 1.210,00 € y 300 euros en 2025.") == {
        Decimal("1210.00"),
        Decimal(300),
    }


def test_el_marcador_conocido_se_sustituye_y_el_desconocido_no():
    shown, guard = _guarded([TEXTS[4]])

    assert shown == f"Total 1210,00 € y {UNAVAILABLE_FIGURE}."
    assert (guard.report.markers, guard.report.unknown_markers) == (1, 1)
    assert not guard.report.clean


def test_un_importe_copiado_de_la_herramienta_se_deja_y_se_cuenta():
    shown, guard = _guarded(["Facturaste 1.210,00 € en total."])

    assert shown == "Facturaste 1.210,00 € en total."
    assert guard.report.copied_amounts == 1


def test_un_importe_inventado_no_llega_al_usuario():
    shown, guard = _guarded(["La media es 403,33 € por factura."])

    assert shown == f"La media es {UNVERIFIED_FIGURE} por factura."
    assert guard.report.unverified_amounts == 1


def test_los_numeros_que_no_son_importes_no_se_tocan():
    shown, guard = _guarded(["En 2025 hiciste 12 facturas y 40 horas."])

    assert shown == "En 2025 hiciste 12 facturas y 40 horas."
    assert guard.report.clean


def test_los_importes_de_la_conversacion_ya_mostrados_se_admiten():
    guard = FigureGuard(FigureBook(allowed=amounts_in("Antes: 450,00 €.")))

    assert guard.feed("Como te dije, 450,00 €.") + guard.flush() == "Como te dije, 450,00 €."


def test_un_trozo_que_acaba_en_la_moneda_no_deja_pasar_la_cifra():
    """La regresión: «999,99 » y «€ » en dos trozos dejaban la cifra sin comprobar."""
    shown, guard = _guarded(["Te ", "debe ", "999,99 ", "€ ", "y ", "nada."])

    assert "999,99" not in shown
    assert guard.report.unverified_amounts == 1


@pytest.mark.req("RF-CM-04")
@given(st.decimals(min_value=-MAX_ABS_AMOUNT, max_value=MAX_ABS_AMOUNT, places=4, allow_nan=False))
def test_un_precio_de_cuatro_decimales_se_escribe_y_se_reconoce_al_copiarlo(value):
    price = UnitPrice(value)
    book = FigureBook()
    marker = book.register("r1", ["precio"], price)
    shown = format_figure(price)
    guard = FigureGuard(book)

    assert guard.feed(f"A {marker}/m, o sea, {shown}.") + guard.flush() == (
        f"A {shown}/m, o sea, {shown}."
    )
    assert (guard.report.markers, guard.report.copied_amounts) == (1, 1)


@pytest.mark.req("RF-CM-04")
def test_un_precio_inventado_de_cuatro_decimales_no_llega_al_usuario():
    shown, guard = _guarded(["Sale a 0,1235 € el metro, o 0,1236 sin IVA."])

    assert shown == f"Sale a {UNVERIFIED_FIGURE} el metro, o {UNVERIFIED_FIGURE} sin IVA."
    assert guard.report.unverified_amounts == 2


@given(st.decimals(min_value=-MAX_ABS_AMOUNT, max_value=MAX_ABS_AMOUNT, places=2, allow_nan=False))
def test_el_importe_que_sustituye_el_servidor_se_lee_y_se_reconoce_al_copiarlo(amount):
    # Lo que escribe el marcador se lee igual al volver (parse_amount) y, si el
    # modelo lo copia tal cual, con o sin moneda, la comprobación lo deja (R6-01).
    money = Money(amount)
    shown = format_euros(money)
    number = shown.removesuffix(" €")
    assert parse_amount(number) == money.amount
    assert amounts_in(f"Fueron {shown}.") == {money.amount}
    book = FigureBook()
    book.register("r1", ["total"], money)
    for text in (f"Son {shown} en total.", f"Son {number} en total."):
        guard = FigureGuard(book)
        assert guard.feed(text) + guard.flush() == text
        assert guard.report.copied_amounts == 1
        assert guard.report.unverified_amounts == 0


@given(
    st.sampled_from(TEXTS),
    st.lists(st.integers(min_value=1, max_value=60), min_size=0, max_size=8),
)
def test_el_resultado_no_depende_de_como_lleguen_los_trozos(text, cuts):
    positions = sorted({cut for cut in cuts if cut < len(text)})
    chunks = [text[a:b] for a, b in zip([0, *positions], [*positions, len(text)], strict=True)]

    assert _guarded(chunks)[0] == _guarded([text])[0]


# ------------------------------------------------------------------ cifras sin moneda (S6-08)


@pytest.mark.owasp("LLM09")
@pytest.mark.parametrize(
    "amount",
    [
        "1.234,56",
        "234,50",
        "1234.56",
        "12.500",
        "1.234,5",
        "-45,10",
        # S6-R-05: en inglés y con un solo decimal.
        "1,234.56",
        "1,234,567.8",
        "-1,234.56",
        "12,500",
        "1234,5",
        "12,5",
        "0,5",
    ],
)
def test_una_cifra_con_forma_de_importe_sin_moneda_se_comprueba(amount):
    shown, guard = _guarded([f"La media sale a {amount} por factura."])

    assert shown == f"La media sale a {UNVERIFIED_FIGURE} por factura."
    assert guard.report.unverified_amounts == 1


@pytest.mark.owasp("LLM09")
@pytest.mark.parametrize(
    "text",
    [
        "Te debe 1.234,56 € en total.",
        "Te debe 1.234,56 EUR en total.",
        "Te debe EUR 1.234,56 en total.",
        "Te debe 1234.5 euros en total.",
        "Te debe 1,234.56 € en total.",
        "Te debe EUR 1,234.56 en total.",
    ],
)
def test_la_moneda_detras_o_delante_tambien_se_comprueba(text):
    shown, guard = _guarded([text])

    assert UNVERIFIED_FIGURE in shown
    assert guard.report.unverified_amounts == 1


@pytest.mark.parametrize(
    "text",
    [
        "La factura FK-2026-0001 es del 08.12.2026 y la F-2026-0002, del 8/12/2026.",
        "El NIF 12.345.678-Z y el B12345674 no son importes.",
        "Son 2,50 horas, 12,75 m² y 3,20 metros lineales.",
        "Un 21,00 % de IVA y 1.500 kg de mortero.",
        "En 2025 hiciste 12 facturas y 40 horas, versión 2.13.0.",
        # S6-R-05: las formas nuevas, con unidad o dentro de otra cosa.
        "Son 2,5 horas, 1,5 m², 12,500 kg y un 10,5 % más.",
        "El NIF 12,345,678-Z, la ref. A1,234.56 y la B-1234,5 no son importes.",
        "Del 1.12.2026 al 8/12/2026 y del 1,12,2026; v1,234.5 y 2.13.0.",
        "Tienes 3 facturas: FK-2026-0001, FK-2026-0002 y FK-2026-0003.",
    ],
)
def test_fechas_identificadores_y_cantidades_con_unidad_no_se_tocan(text):
    shown, guard = _guarded([text])

    assert shown == text
    assert guard.report.clean


def test_un_importe_de_la_herramienta_escrito_sin_moneda_se_deja():
    shown, guard = _guarded(["Facturaste 1.210,00 en total."])

    assert shown == "Facturaste 1.210,00 en total."
    assert guard.report.copied_amounts == 1


def test_un_numero_de_la_herramienta_que_no_es_importe_se_deja_sin_moneda():
    book = _book()
    book.note_number(Decimal("2.5"))
    guard = FigureGuard(book)

    shown = guard.feed("Usaste 2,50 de media y 3,75 en otra.") + guard.flush()

    assert shown == f"Usaste 2,50 de media y {UNVERIFIED_FIGURE} en otra."
    # Con moneda, un número que no es importe no vale: solo los importes.
    guard = FigureGuard(book)
    assert UNVERIFIED_FIGURE in guard.feed("Son 2,50 €.") + guard.flush()


@pytest.mark.owasp("LLM09")
def test_de_1500_euros_en_ingles_no_se_comprueba_solo_el_500():
    """S6-R-05: «1,500 €» se comprobaba como «500 €», que podía ser de una herramienta."""
    book = FigureBook()
    book.register("r1", ["total"], Money.of("500.00"))
    guard = FigureGuard(book)

    shown = guard.feed("Te debe 1,500 € en total.") + guard.flush()

    assert shown == f"Te debe {UNVERIFIED_FIGURE} en total."
    assert guard.report.unverified_amounts == 1


@pytest.mark.owasp("LLM09")
def test_los_numeros_de_la_herramienta_en_ingles_o_con_un_decimal_se_dejan():
    book = FigureBook()
    book.register("r1", ["total"], Money.of("1234.56"))
    book.note_number(Decimal("2.5"))
    book.note_number(Decimal("12.5"))
    guard = FigureGuard(book)
    text = "Facturaste 1,234.56 en total, 2,5 de media y 12,500 de cantidad."

    assert guard.feed(text) + guard.flush() == text
    assert guard.report.copied_amounts == 3


@pytest.mark.owasp("LLM09")
def test_12500_en_ingles_se_lee_como_lo_lee_el_usuario():
    # La herramienta dio 12.500, pero «12,500» se lee 12,5: no se deja.
    book = FigureBook()
    book.note_number(Decimal(12500))
    guard = FigureGuard(book)

    assert guard.feed("Son 12,500 en total.") + guard.flush() == (
        f"Son {UNVERIFIED_FIGURE} en total."
    )


@pytest.mark.owasp("LLM09")
@given(st.lists(st.integers(min_value=1, max_value=70), min_size=0, max_size=10))
def test_las_cifras_en_ingles_o_con_un_decimal_se_comprueban_lleguen_como_lleguen(cuts):
    text = "La media sale a 1,234.56 por factura, 1234,5 al mes y 12,500 de más."
    positions = sorted({cut for cut in cuts if cut < len(text)})
    chunks = [text[a:b] for a, b in zip([0, *positions], [*positions, len(text)], strict=True)]

    shown, guard = _guarded(chunks)

    assert shown == (
        f"La media sale a {UNVERIFIED_FIGURE} por factura, {UNVERIFIED_FIGURE} al mes "
        f"y {UNVERIFIED_FIGURE} de más."
    )
    assert guard.report.unverified_amounts == 3


@given(st.lists(st.integers(min_value=1, max_value=80), min_size=0, max_size=10))
def test_lo_que_no_es_importe_sigue_sin_tocarse_lleguen_como_lleguen(cuts):
    text = "El 8/12/2026, FK-2026-0001, NIF 12.345.678-Z, 2,5 horas, 1,5 m² y v2.13.0."
    positions = sorted({cut for cut in cuts if cut < len(text)})
    chunks = [text[a:b] for a, b in zip([0, *positions], [*positions, len(text)], strict=True)]

    shown, guard = _guarded(chunks)

    assert shown == text
    assert guard.report.clean


def test_lo_que_va_delante_de_la_cifra_cuenta_aunque_llegue_en_otro_trozo():
    shown, guard = _guarded(["Ref. A", "12,50 y B-", "1.234,56 sin más."])

    assert shown == "Ref. A12,50 y B-1.234,56 sin más."
    assert guard.report.clean


# ------------------------------------------- importes que ha escrito el usuario


@pytest.mark.req("RN-04")
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cóbrale 480 de la factura", {Decimal(480)}),
        ("me pagó 1.250,50 € en efectivo", {Decimal("1250.50")}),
        ("anticipo de 500€ y otros 120,5", {Decimal(500), Decimal("120.5")}),
        ("el punto de luz era a 40, no a 45", {Decimal(40), Decimal(45)}),
        ("sin cifras", set()),
    ],
)
def test_las_cifras_del_usuario_se_leen_aunque_no_lleven_moneda(text, expected):
    # ADR-018, Bloque 8: un importe que propone el agente tiene que estar aquí.
    assert user_amounts(text) == expected


@pytest.mark.req("RN-04")
def test_una_cifra_pegada_a_un_identificador_no_es_un_importe_del_usuario():
    assert Decimal(2026) not in user_amounts("la factura F-2026-0012")
    assert Decimal(12) not in user_amounts("la referencia c12")


@pytest.mark.req("RN-15")
@pytest.mark.parametrize(
    ("cost", "text"),
    [
        ("0.1234", "Cable a 0,1234"),
        ("0.1234", "Cable a 0,12"),
        ("0.1234", "Cable a 0,123 el metro"),
        ("12.5", "Enchufe PVP12,50"),
        ("12.5", "Enchufes 3x12,50"),
        ("12.5", "Enchufe-12.50"),
        ("12.5", "Enchufe a 12'50"),
        ("12.5", "Enchufe a 12\N{RIGHT SINGLE QUOTATION MARK}50/ud"),
        ("1234.5", "Cuadro a 1.234,50"),
        ("20", "Tubo a 20 el metro"),
    ],
)
def test_un_precio_de_coste_se_reconoce_escrito_de_otra_forma(cost, text):
    assert prices_in(text, [Decimal(cost)])


@pytest.mark.req("RN-15")
@pytest.mark.parametrize(
    ("cost", "text"),
    [
        ("20", "Tubo de 20 mm"),
        ("2.5", "Manguera 3x2,5 mm\N{SUPERSCRIPT TWO}"),
        ("2.4999", "Cable de 2,5mm2"),
        ("60", "Bombilla de 60 W"),
        ("20", "Tubo de 200 mm y 120 codos"),
        ("0.0004", "Cable, tramo 0"),
        ("12.5", "Cable a 12,51"),
    ],
)
def test_una_medida_u_otra_cifra_no_es_un_precio_de_coste(cost, text):
    assert prices_in(text, [Decimal(cost)]) == frozenset()
