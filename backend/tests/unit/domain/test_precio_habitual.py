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


# ------------------------------------------------------- margen del 15 % (ADR-023)


def test_un_precio_a_menos_del_15_por_ciento_de_la_mediana_no_es_atipico():
    # Con precios redondeados que se repiten la MAD es cero: sin el margen,
    # 32,00 € (un 10 % más) quedaba fuera dos veces de cinco.
    prices = _prices("29.00", "29.00", "29.00", "32.00", "32.00")
    assert outliers(prices) == (False,) * 5
    price = usual_price(prices)
    assert price is not None
    assert (price.minimum, price.maximum, price.excluded_count) == (*_prices("29.00", "32.00"), 0)


def test_con_la_mad_casi_cero_un_6_por_ciento_sigue_contando():
    # Caso real del generador: la MAD es el 0,4 % de la mediana.
    prices = _prices("34.78", "34.92", "35.09", "37.33", "34.14", "35.09")
    assert not any(outliers(prices))


def test_pasado_el_margen_decide_la_mad():
    prices = _prices("100.00", "101.00", "99.00", "100.00", "116.00")
    # 116,00 se aleja un 16 % y su puntuación z pasa de 3,5: atípico.
    assert outliers(prices)[-1]
    # Con muestras muy dispersas, el mismo 16 % es normal.
    spread = _prices("80.00", "100.00", "120.00", "90.00", "116.00")
    assert not outliers(spread)[-1]


@given(
    st.lists(st.integers(min_value=1_00, max_value=10_000_00), min_size=3, max_size=30),
)
def test_ninguna_muestra_a_menos_del_15_por_ciento_de_la_mediana_se_excluye(cents):
    prices = [Money(Decimal(c) / 100) for c in cents]
    ordered = sorted(price.as_fraction() for price in prices)
    middle = len(ordered) // 2
    center = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
    for price, outlier in zip(prices, outliers(prices), strict=True):
        if abs(price.as_fraction() - center) <= center * 15 / 100:
            assert not outlier
