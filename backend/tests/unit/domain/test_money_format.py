"""Formato de importes en euros, el mismo que el del frontend (RNF-11, R6-01)."""

from decimal import Decimal

import pytest

from kapataz.domain.billing.money import Money
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.money_format import format_decimal, format_euros, format_unit_price

pytestmark = pytest.mark.req("RNF-11")


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("0", "0,00 €"),
        ("0.5", "0,50 €"),
        ("999.99", "999,99 €"),
        # Como Intl.NumberFormat("es-ES"): con cuatro cifras enteras no se agrupa.
        ("1300", "1300,00 €"),
        ("9999.99", "9999,99 €"),
        ("10000", "10.000,00 €"),
        ("13000", "13.000,00 €"),
        ("1234567.89", "1.234.567,89 €"),
        ("21474836.47", "21.474.836,47 €"),
        ("-0.5", "-0,50 €"),
        ("-1300", "-1300,00 €"),
        ("-12345.6", "-12.345,60 €"),
    ],
)
def test_formato_espanol_con_millares_desde_cinco_cifras(amount: str, expected: str) -> None:
    assert format_euros(Money.of(amount)) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("24", "24"),
        ("24.000", "24"),
        ("2.125", "2,125"),
        ("12.50", "12,5"),
        ("0.1", "0,1"),
        ("100", "100"),
        ("1E+3", "1000"),
        ("999999.999", "999.999,999"),
        ("-1.5", "-1,5"),
    ],
)
def test_una_cantidad_va_sin_ceros_de_mas(value: str, expected: str) -> None:
    assert format_decimal(Decimal(value)) == expected


@pytest.mark.req("RF-CM-04")
@pytest.mark.parametrize(
    ("price", "expected"),
    [
        ("0.1234", "0,1234 €"),
        ("0.1250", "0,125 €"),
        ("10", "10,00 €"),
        ("9999.5", "9999,50 €"),
        ("12345.6789", "12.345,6789 €"),
        ("-0.0617", "-0,0617 €"),
    ],
)
def test_un_precio_de_compra_lleva_de_dos_a_cuatro_decimales(price: str, expected: str) -> None:
    assert format_unit_price(UnitPrice.of(price)) == expected


def test_el_espacio_ante_el_simbolo_es_normal() -> None:
    assert format_euros(Money.of("1300")).endswith("0 €")
    assert "\N{NO-BREAK SPACE}" not in format_euros(Money.of("13000"))
