"""Precio unitario impreso, con hasta cuatro decimales (ADR-036, R9b-04; RN-01, RN-03)."""

from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.billing.calculation import line_base
from kapataz.domain.billing.errors import InvalidAmountError
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.documents.unit_price import UnitPrice, line_amount


@pytest.mark.req("RN-01")
@pytest.mark.parametrize("value", [1, 0.1234, "1.20"])
def test_un_precio_solo_admite_decimal(value: object) -> None:
    with pytest.raises(TypeError):
        UnitPrice(value)  # type: ignore[arg-type]


@pytest.mark.req("RN-01")
@pytest.mark.parametrize("value", ["0.12345", "NaN", "Infinity", "100000000000"])
def test_un_precio_que_no_cabe_se_rechaza_sin_redondear(value: str) -> None:
    with pytest.raises(InvalidAmountError):
        UnitPrice.of(value)


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize(
    ("value", "shown", "whole"),
    [
        ("10", "10.00", True),
        ("1.2", "1.20", True),
        ("0.125", "0.125", False),
        ("0.1234", "0.1234", False),
        ("-1.2000", "-1.20", True),
        ("-0", "0.00", True),
    ],
)
def test_un_precio_se_escribe_con_los_decimales_que_tiene(
    value: str, shown: str, whole: bool
) -> None:
    price = UnitPrice.of(value)
    assert (str(price), price.is_whole_cents) == (shown, whole)


@pytest.mark.req("RN-01")
def test_un_precio_solo_pasa_a_importe_si_no_hay_que_redondear() -> None:
    assert UnitPrice.of("1.20").to_money() == Money.of("1.20")
    with pytest.raises(InvalidAmountError):
        UnitPrice.of("1.201").to_money()


@pytest.mark.req("RN-03")
@pytest.mark.parametrize(
    ("value", "rounded"),
    [
        (Fraction(1, 3), "0.3333"),
        (Fraction(5, 100000), "0.0001"),
        (Fraction(-5, 100000), "-0.0001"),
    ],
)
def test_un_precio_calculado_se_redondea_a_cuatro_decimales(value: Fraction, rounded: str) -> None:
    assert UnitPrice.round(value) == UnitPrice.of(rounded)


@pytest.mark.req("RN-03")
@pytest.mark.parametrize(
    ("quantity", "price", "discount", "amount"),
    [
        # Con el precio en céntimos (0,12) saldrían 120,00.
        ("1000", "0.1234", None, "123.40"),
        ("100", "1.25", "10", "112.50"),
        # Se redondea una vez, al final, y la mitad hacia arriba.
        ("3", "0.115", None, "0.35"),
        ("20", "-1.20", None, "-24.00"),
    ],
)
def test_el_importe_de_una_linea_se_redondea_una_vez(
    quantity: str, price: str, discount: str | None, amount: str
) -> None:
    applied = None if discount is None else Percentage.of(discount)
    assert line_amount(Quantity.of(quantity), UnitPrice.of(price), applied) == Money.of(amount)


@pytest.mark.req("RN-03")
@given(
    st.decimals(min_value="0.001", max_value=5000, places=3),
    st.decimals(min_value=0, max_value=5000, places=2),
    st.decimals(min_value=0, max_value=100, places=2),
)
def test_con_dos_decimales_da_lo_mismo_que_la_linea_de_una_factura(
    quantity: Decimal, price: Decimal, discount: Decimal
) -> None:
    units, rebate = Quantity(quantity), Percentage(discount)
    assert line_amount(units, UnitPrice(price), rebate) == line_base(units, Money(price), rebate)
