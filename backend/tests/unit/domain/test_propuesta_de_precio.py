"""Precio propuesto para una línea y su origen (RN-06, RN-07, ADR-023; P1 y P2 del Bloque 7)."""

import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.errors import InvalidQuoteError
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import PriceReferenceKind, PriceSourceKind
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.catalog.price_proposal import (
    MAX_PRICE_SAMPLES,
    PricePoint,
    PricePointOrigin,
    SimilarQuotePrice,
    propose_price,
    sample_window_start,
    select_price_points,
    select_samples,
)
from kapataz.domain.catalog.units import normalize_unit, units_compatible
from kapataz.infrastructure.clock import FrozenClock

TODAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 9, tzinfo=UTC)


def money(amount: str) -> Money:
    return Money(Decimal(amount))


def point(
    price: str,
    on: date = TODAY,
    unit: str | None = None,
    origin: PricePointOrigin = PricePointOrigin.HISTORICAL_INVOICE,
) -> PricePoint:
    return PricePoint(unit_price=money(price), unit=unit, on=on, origin=origin)


def catalog_item(price: str | None = "50.00", unit: str = "ud") -> CatalogItem:
    return CatalogItem(
        id=CatalogItemId(uuid4()),
        tenant_id=TenantId(uuid4()),
        concept="Punto de luz",
        unit=unit,
        reference_price=None if price is None else money(price),
        origin=CatalogItemOrigin.MANUAL,
        is_material=False,
        created_at=NOW,
    )


def similar(price: str = "48.00", unit: str | None = "ud") -> SimilarQuotePrice:
    return SimilarQuotePrice(
        reference_kind=PriceReferenceKind.HISTORICAL_QUOTE,
        quote_id=uuid4(),
        unit_price=money(price),
        unit=unit,
    )


TWELVE = [
    point(price, TODAY - timedelta(days=i))
    for i, price in enumerate(
        ["40", "42", "43", "44", "45", "45", "45", "46", "47", "48", "50", "52"]
    )
]


# ------------------------------------------------------------------ escenario


@pytest.mark.req("RN-06")
@pytest.mark.req("RN-07")
def test_doce_facturas_con_mediana_de_45_proponen_45_y_lo_dicen():
    # Escenario «Presupuesto por voz con precios del histórico», en el dominio.
    proposal = propose_price(unit="ud", today=TODAY, points=TWELVE)
    assert proposal.unit_price == money("45.00")
    source = proposal.source
    assert source.kind is PriceSourceKind.HISTORY_MEDIAN
    assert source.sample_count == 12
    assert (source.minimum, source.maximum, source.excluded_count) == (
        money("40.00"),
        money("52.00"),
        0,
    )


# ------------------------------------------------------------------ prioridad, P1


@pytest.mark.req("RN-06")
def test_el_presupuesto_parecido_pedido_gana_al_catalogo_y_a_la_mediana():
    wanted = similar()
    proposal = propose_price(
        unit="ud", today=TODAY, points=TWELVE, catalog_item=catalog_item(), similar_quote=wanted
    )
    assert proposal.unit_price == money("48.00")
    assert proposal.source.kind is PriceSourceKind.SIMILAR_QUOTE
    assert proposal.source.reference_id == wanted.quote_id
    assert proposal.source.reference_kind is PriceReferenceKind.HISTORICAL_QUOTE
    # La mediana se calcula igual, para enseñarla.
    assert proposal.usual is not None
    assert proposal.usual.median == money("45.00")


@pytest.mark.req("RN-06")
def test_el_catalogo_gana_a_la_mediana():
    item = catalog_item("50.00")
    proposal = propose_price(unit="ud", today=TODAY, points=TWELVE, catalog_item=item)
    assert (proposal.unit_price, proposal.source.kind) == (money("50.00"), PriceSourceKind.CATALOG)
    assert proposal.source.reference_id == item.id


@pytest.mark.req("RN-06")
@pytest.mark.req("RF-CF-02")
def test_un_concepto_sin_precio_o_archivado_no_propone():
    archived = catalog_item().archive(clock=FrozenClock(NOW))
    for item in (catalog_item(None), archived):
        proposal = propose_price(unit="ud", today=TODAY, points=TWELVE, catalog_item=item)
        assert proposal.source.kind is PriceSourceKind.HISTORY_MEDIAN


@pytest.mark.req("RN-06")
def test_una_unidad_distinta_salta_al_siguiente_origen_y_lo_dice():
    proposal = propose_price(
        unit="ud",
        today=TODAY,
        points=TWELVE,
        catalog_item=catalog_item(unit="m"),
        similar_quote=similar(unit="h"),
    )
    assert proposal.source.kind is PriceSourceKind.HISTORY_MEDIAN
    assert proposal.unit_mismatch == (PriceSourceKind.SIMILAR_QUOTE, PriceSourceKind.CATALOG)


@pytest.mark.req("RN-06")
@pytest.mark.req("RN-07")
def test_sin_origen_la_linea_queda_sin_precio_y_se_avisa_si_hay_pocas_muestras():
    nothing = propose_price(unit=None, today=TODAY, points=[])
    assert (nothing.unit_price, nothing.source.kind) == (None, PriceSourceKind.NONE)
    assert nothing.usual is None
    assert not nothing.needs_more_samples

    two = propose_price(unit=None, today=TODAY, points=[point("40.00"), point("42.00")])
    assert two.unit_price is None
    assert two.needs_more_samples
    assert two.usual is not None
    assert two.usual.sample_count == 2


@pytest.mark.req("RN-07")
def test_con_tres_muestras_ya_se_propone():
    three = [point("40.00"), point("42.00"), point("44.00")]
    assert propose_price(unit=None, today=TODAY, points=three).unit_price == money("42.00")


@pytest.mark.req("RN-07")
def test_tres_muestras_con_un_atipico_no_llegan_al_minimo():
    # Tras excluir el atípico quedan dos: se enseñan, pero no se proponen.
    points = [point("45.00"), point("45.00"), point("45.00"), point("4500.00")]
    assert propose_price(unit=None, today=TODAY, points=points).source.kind is (
        PriceSourceKind.HISTORY_MEDIAN
    )
    few = [point("45.00"), point("45.00"), point("900.00")]
    proposal = propose_price(unit=None, today=TODAY, points=few)
    assert proposal.unit_price is None
    assert proposal.usual is not None
    assert proposal.usual.excluded_count == 1


# ------------------------------------------------------------------ muestras, P2


@pytest.mark.req("RN-07")
def test_la_ventana_es_de_36_meses():
    assert sample_window_start(TODAY) == date(2023, 12, 10)
    assert sample_window_start(date(2027, 2, 28)) == date(2024, 2, 28)
    assert sample_window_start(date(2028, 2, 29)) == date(2025, 2, 28)
    assert sample_window_start(date(2026, 3, 31)) == date(2023, 3, 31)
    old = point("10.00", date(2023, 12, 9))
    edge = point("20.00", date(2023, 12, 10))
    future = point("30.00", TODAY + timedelta(days=1))
    assert select_price_points([old, edge, future], unit=None, today=TODAY) == (edge,)


@pytest.mark.req("RN-07")
def test_cuentan_las_200_mas_recientes():
    points = [point("50.00", TODAY - timedelta(days=i)) for i in range(250)]
    selected = select_price_points(points, unit=None, today=TODAY)
    assert len(selected) == MAX_PRICE_SAMPLES == 200
    assert min(p.on for p in selected) == TODAY - timedelta(days=199)


@pytest.mark.req("RN-07")
def test_solo_cuentan_las_muestras_de_una_unidad_compatible():
    points = [point("45.00", unit="Ud."), point("12.00", unit="m"), point("44.00", unit=None)]
    selected = select_price_points(points, unit="ud", today=TODAY)
    assert [p.unit_price for p in selected] == [money("45.00"), money("44.00")]


@pytest.mark.req("RN-07")
@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("Ud.", "ud"),
        ("uds", "ud"),
        ("Unidad", "ud"),
        ("m²", "m2"),
        ("M2", "m2"),
        ("m. l.", "m"),
        ("horas", "h"),
        ("Día", "dia"),
        ("P.A.", "pa"),
        ("caja", "caja"),
        ("  ", None),
        (None, None),
    ],
)
def test_unidades_normalizadas(raw, normalized):
    assert normalize_unit(raw) == normalized


@pytest.mark.req("RN-07")
def test_una_unidad_que_falta_no_separa():
    assert units_compatible(None, "m2")
    assert units_compatible("ud", None)
    assert units_compatible("m²", "M2")
    assert not units_compatible("m", "m2")


@pytest.mark.req("RN-07")
def test_una_muestra_es_un_precio_positivo_de_una_factura():
    with pytest.raises(InvalidQuoteError):
        point("0.00")
    with pytest.raises(InvalidQuoteError):
        point("-10.00")
    assert {origin.value for origin in PricePointOrigin} == {
        "issued_invoice",
        "historical_invoice",
    }
    with pytest.raises(InvalidQuoteError):
        SimilarQuotePrice(
            reference_kind=PriceReferenceKind.CATALOG_ITEM,
            quote_id=uuid4(),
            unit_price=money("1.00"),
            unit=None,
        )
    with pytest.raises(InvalidQuoteError):
        similar("0.00")


# ------------------------------------------------------------------ propiedades

_prices = st.decimals(min_value=Decimal("0.01"), max_value=Decimal(10000), places=2).map(Money)
_days = st.integers(min_value=0, max_value=40 * 30)
_units = st.sampled_from([None, "ud", "m", "m2"])
_points = st.lists(
    st.builds(
        lambda price, days, unit: PricePoint(
            unit_price=price,
            unit=unit,
            on=TODAY - timedelta(days=days),
            origin=PricePointOrigin.ISSUED_INVOICE,
        ),
        _prices,
        _days,
        _units,
    ),
    max_size=260,
)


@pytest.mark.req("RN-07")
@given(points=_points, unit=_units, seed=st.integers())
def test_la_propuesta_no_depende_del_orden_de_las_muestras(points, unit, seed):
    shuffled = list(points)
    random.Random(seed).shuffle(shuffled)
    first = propose_price(unit=unit, today=TODAY, points=points)
    second = propose_price(unit=unit, today=TODAY, points=shuffled)
    assert first == second


@pytest.mark.req("RN-07")
@given(points=_points, unit=_units)
def test_la_mediana_propuesta_esta_en_el_rango_de_las_muestras_que_cuentan(points, unit):
    proposal = propose_price(unit=unit, today=TODAY, points=points)
    selected = select_price_points(points, unit=unit, today=TODAY)
    assert len(selected) <= MAX_PRICE_SAMPLES
    assert all(units_compatible(p.unit, unit) for p in selected)
    if proposal.source.kind is PriceSourceKind.HISTORY_MEDIAN:
        assert proposal.unit_price is not None
        prices = [p.unit_price for p in selected]
        assert min(prices) <= proposal.unit_price <= max(prices)
        assert proposal.source.sample_count is not None
        assert proposal.source.sample_count >= 3
    else:
        assert proposal.unit_price is None


@pytest.mark.req("RN-07")
@given(base=st.lists(_prices, min_size=5, max_size=30))
def test_un_valor_extremo_anadido_no_mueve_el_rango(base):
    # Muestras parecidas (±5 %) y una cien veces mayor: la extrema queda fuera.
    center = base[0]
    similar_prices = [
        Money.round(center.as_fraction() * (95 + i % 11) / 100) for i in range(len(base))
    ]
    points = [point(str(p.amount)) for p in similar_prices if p.is_positive()]
    extreme = point(str(Money.round(center.as_fraction() * 100).amount))
    with_extreme = propose_price(unit=None, today=TODAY, points=[*points, extreme])
    assert with_extreme.usual is not None
    assert with_extreme.usual.maximum < extreme.unit_price


@pytest.mark.req("RF-CF-02")
def test_archivar_un_concepto_no_lo_borra_y_se_puede_restaurar():
    clock = FrozenClock(NOW)
    item = catalog_item()
    archived = item.archive(clock=clock)
    assert (archived.is_active, archived.archived_at) == (False, NOW)
    assert archived.archive(clock=clock) is archived
    assert archived.restore() == item
    assert (archived.id, archived.concept) == (item.id, item.concept)


@pytest.mark.req("RN-07")
def test_la_seleccion_conserva_lo_que_acompana_a_cada_muestra_y_dice_si_recorta():
    # El caso de uso cita el documento de cada muestra: la selección es genérica.
    cited = [(f"doc-{i}", point("50.00", TODAY - timedelta(days=i))) for i in range(203)]
    selection = select_samples(cited, lambda pair: pair[1], unit=None, today=TODAY)
    assert selection.capped
    assert [doc for doc, _ in selection.selected[:2]] == ["doc-0", "doc-1"]
    assert len(selection.selected) == MAX_PRICE_SAMPLES
    few = select_samples(cited[:3], lambda pair: pair[1], unit="m", today=TODAY)
    assert not few.capped
    assert len(few.selected) == 3
