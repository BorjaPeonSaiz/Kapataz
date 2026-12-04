"""Precio habitual: mediana sin atípicos por MAD, con aviso por debajo de 3 muestras (RN-07)."""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.billing.money import Money
from kapataz.domain.catalog.usual_price import MIN_SAMPLES, outliers, usual_price

pytestmark = pytest.mark.req("RN-07")


def _prices(*amounts: str) -> list[Money]:
    return [Money(Decimal(amount)) for amount in amounts]


_PRICES = st.lists(
    st.integers(min_value=1, max_value=10_000_000).map(lambda cents: Money(Decimal(cents) / 100)),
    min_size=1,
    max_size=40,
)


def test_sin_muestras_no_hay_precio():
    assert usual_price([]) is None
    assert outliers([]) == ()


def test_mediana_rango_y_muestras():
    price = usual_price(_prices("800.00", "850.00", "820.00"))
    assert price is not None
    assert (price.median, price.minimum, price.maximum) == tuple(
        _prices("820.00", "800.00", "850.00")
    )
    assert (price.sample_count, price.excluded_count) == (3, 0)
    assert price.is_reliable


def test_con_numero_par_la_mediana_es_la_media_de_las_centrales_redondeada():
    price = usual_price(_prices("10.00", "10.01"))
    assert price is not None
    # 10,005 se redondea a la mitad hacia fuera (RN-03).
    assert price.median == Money(Decimal("10.01"))


@pytest.mark.parametrize("count", [1, MIN_SAMPLES - 1])
def test_con_menos_de_tres_se_avisa_y_no_se_excluye_nada(count):
    prices = _prices("100.00", "9000.00")[:count]
    price = usual_price(prices)
    assert price is not None
    assert not price.is_reliable
    assert price.excluded_count == 0
    assert outliers(prices) == (False,) * count


def test_un_precio_disparatado_no_mueve_el_precio_habitual():
    prices = _prices("45.00", "48.00", "50.00", "52.00", "4800.00")
    assert outliers(prices) == (False, False, False, False, True)
    price = usual_price(prices)
    assert price is not None
    assert (price.median, price.maximum) == tuple(_prices("49.00", "52.00"))
    assert (price.sample_count, price.excluded_count) == (4, 1)


def test_si_mas_de_la_mitad_coinciden_el_resto_es_atipico():
    # MAD cero: el precio que se repite es el habitual.
    prices = _prices("60.00", "60.00", "60.00", "75.00")
    assert outliers(prices) == (False, False, False, True)
    price = usual_price(prices)
    assert price is not None
    assert (price.median, price.minimum, price.maximum) == tuple(_prices("60.00", "60.00", "60.00"))


@given(_PRICES, st.randoms(use_true_random=False))
def test_no_depende_del_orden_de_las_muestras(prices, random):
    shuffled = list(prices)
    random.shuffle(shuffled)
    assert usual_price(shuffled) == usual_price(prices)


@given(_PRICES)
def test_la_mediana_queda_dentro_del_rango_de_lo_que_cuenta(prices):
    price = usual_price(prices)
    assert price is not None
    assert min(prices) <= price.minimum <= price.median <= price.maximum <= max(prices)
    assert price.sample_count + price.excluded_count == len(prices)
    # Nunca se excluye la mayoría: la mediana no puede ser atípica.
    assert price.sample_count > len(prices) // 2


@given(
    st.lists(st.integers(min_value=90_00, max_value=110_00), min_size=4, max_size=30),
    st.integers(min_value=10, max_value=1000),
)
def test_un_unico_extremo_se_excluye(cents, factor):
    prices = [Money(Decimal(c) / 100) for c in cents]
    extreme = Money(Decimal(max(cents) * factor) / 100)
    flags = outliers([*prices, extreme])
    assert flags[-1]
