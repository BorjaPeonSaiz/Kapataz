"""Periodos con nombre resueltos con el reloj, en la hora de España (RF-CO-05)."""

from datetime import UTC, date, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.use_cases.queries.common import (
    InvoicedGrouping,
    RelativePeriod,
    bucket_of,
    check_limit,
    resolve_period,
    today_in,
)
from kapataz.infrastructure.clock import FrozenClock

pytestmark = pytest.mark.req("RF-CO-05")


def _range(start: tuple[int, int, int], end: tuple[int, int, int]) -> DateRange:
    return DateRange(date(*start), date(*end))


def test_hoy_es_la_fecha_de_espana_y_no_la_utc():
    # Las 23:30 UTC del 31 de diciembre ya son el 1 de enero en Madrid.
    assert today_in(FrozenClock(datetime(2026, 12, 31, 23, 30, tzinfo=UTC))) == date(2027, 1, 1)
    # En verano, la diferencia es de dos horas.
    assert today_in(FrozenClock(datetime(2026, 7, 31, 21, 59, tzinfo=UTC))) == date(2026, 7, 31)
    assert today_in(FrozenClock(datetime(2026, 7, 31, 22, 0, tzinfo=UTC))) == date(2026, 8, 1)


@pytest.mark.parametrize(
    ("period", "today", "expected"),
    [
        (RelativePeriod.THIS_MONTH, date(2026, 2, 14), _range((2026, 2, 1), (2026, 2, 28))),
        (RelativePeriod.THIS_MONTH, date(2028, 2, 14), _range((2028, 2, 1), (2028, 2, 29))),
        (RelativePeriod.THIS_MONTH, date(2026, 12, 4), _range((2026, 12, 1), (2026, 12, 31))),
        (RelativePeriod.LAST_MONTH, date(2026, 3, 31), _range((2026, 2, 1), (2026, 2, 28))),
        (RelativePeriod.LAST_MONTH, date(2026, 1, 1), _range((2025, 12, 1), (2025, 12, 31))),
        (RelativePeriod.THIS_QUARTER, date(2026, 12, 4), _range((2026, 10, 1), (2026, 12, 31))),
        (RelativePeriod.THIS_QUARTER, date(2026, 4, 1), _range((2026, 4, 1), (2026, 6, 30))),
        (RelativePeriod.LAST_QUARTER, date(2026, 5, 20), _range((2026, 1, 1), (2026, 3, 31))),
        (RelativePeriod.LAST_QUARTER, date(2026, 2, 1), _range((2025, 10, 1), (2025, 12, 31))),
        (RelativePeriod.THIS_YEAR, date(2026, 12, 4), _range((2026, 1, 1), (2026, 12, 31))),
        (RelativePeriod.LAST_YEAR, date(2026, 1, 1), _range((2025, 1, 1), (2025, 12, 31))),
    ],
)
def test_periodos_con_nombre(period, today, expected):
    assert resolve_period(period, today) == expected


def test_unas_fechas_dadas_se_quedan_como_estan():
    given_range = _range((2026, 3, 5), (2026, 3, 9))
    assert resolve_period(given_range, date(2030, 1, 1)) is given_range


def test_un_periodo_no_acaba_antes_de_empezar():
    with pytest.raises(ValueError, match="empieza"):
        _range((2026, 3, 9), (2026, 3, 5))


@given(today=st.dates(min_value=date(2001, 1, 1), max_value=date(2099, 12, 31)))
def test_los_periodos_con_nombre_son_naturales_y_se_encadenan(today):
    this_month = resolve_period(RelativePeriod.THIS_MONTH, today)
    last_month = resolve_period(RelativePeriod.LAST_MONTH, today)
    this_quarter = resolve_period(RelativePeriod.THIS_QUARTER, today)
    last_quarter = resolve_period(RelativePeriod.LAST_QUARTER, today)
    this_year = resolve_period(RelativePeriod.THIS_YEAR, today)

    assert today in this_month
    assert today in this_quarter
    assert today in this_year
    assert (last_month.end - this_month.start).days == -1
    assert (last_quarter.end - this_quarter.start).days == -1
    assert this_month.start.day == 1
    assert this_quarter.start.month in {1, 4, 7, 10}
    assert this_year == DateRange(date(today.year, 1, 1), date(today.year, 12, 31))


@given(day=st.dates(min_value=date(2001, 1, 1), max_value=date(2099, 12, 31)))
def test_cada_dia_cae_en_su_mes_trimestre_y_anio(day):
    month = bucket_of(day, InvoicedGrouping.MONTH)
    quarter = bucket_of(day, InvoicedGrouping.QUARTER)
    year = bucket_of(day, InvoicedGrouping.YEAR)

    assert day in month
    assert month.start in quarter
    assert month.end in quarter
    assert quarter.start in year
    assert quarter.end in year
    assert bucket_of(day, InvoicedGrouping.QUARTER) == resolve_period(
        RelativePeriod.THIS_QUARTER, day
    )


def test_agrupar_por_cliente_no_reparte_por_fechas():
    with pytest.raises(ValueError, match="cliente"):
        bucket_of(date(2026, 12, 4), InvoicedGrouping.CUSTOMER)


@pytest.mark.parametrize("limit", [0, -1, 11])
def test_el_limite_va_de_uno_al_maximo(limit):
    with pytest.raises(ValueError, match="de 1 a 10"):
        check_limit(limit, 10)


def test_los_valores_de_periodo_y_agrupacion_son_trazables():
    # ASCII y en minúsculas: la traza solo guarda texto así (ADR-030).
    for value in [*RelativePeriod, *InvoicedGrouping]:
        assert value.value.isascii()
        assert value.value == value.value.lower()
