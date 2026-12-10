"""Formato de importes en euros, el mismo que el del frontend (RNF-11, R6-01)."""

import pytest

from kapataz.domain.billing.money import Money
from kapataz.domain.money_format import format_euros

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


def test_el_espacio_ante_el_simbolo_es_normal() -> None:
    assert format_euros(Money.of("1300")).endswith("0 €")
    assert "\N{NO-BREAK SPACE}" not in format_euros(Money.of("13000"))
