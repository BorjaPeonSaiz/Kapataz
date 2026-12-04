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
    format_euros,
    parse_amount,
)
from kapataz.domain.billing.money import Money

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
    assert format_euros(Money.of("1234.5")) == "1.234,50 €"
    assert format_euros(Money.of("-0.5")) == "-0,50 €"
    assert parse_amount("1.234,56") == Decimal("1234.56")
    assert parse_amount("1.000") == Decimal(1000)
    assert amounts_in("Fueron 1.210,00 € y 300 euros en 2025.") == {
        Decimal("1210.00"),
        Decimal(300),
    }


def test_el_marcador_conocido_se_sustituye_y_el_desconocido_no():
    shown, guard = _guarded([TEXTS[4]])

    assert shown == f"Total 1.210,00 € y {UNAVAILABLE_FIGURE}."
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


@given(
    st.sampled_from(TEXTS),
    st.lists(st.integers(min_value=1, max_value=60), min_size=0, max_size=8),
)
def test_el_resultado_no_depende_de_como_lleguen_los_trozos(text, cuts):
    positions = sorted({cut for cut in cuts if cut < len(text)})
    chunks = [text[a:b] for a, b in zip([0, *positions], [*positions, len(text)], strict=True)]

    assert _guarded(chunks)[0] == _guarded([text])[0]
