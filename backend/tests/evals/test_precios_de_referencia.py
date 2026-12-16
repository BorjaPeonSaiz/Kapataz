"""Evaluación 4.7 de ``docs/04``: precios de referencia sobre los datos sintéticos (ADR-023).

Sin Claude: corre en el CI. Los umbrales son los que cierran ADR-023 (§6.8 y
§7.8 de ``docs/04``): con el umbral 3,5 y el margen del 15 %, ningún error
grosero sembrado queda dentro y casi ningún precio normal queda fuera.
"""

from datetime import date, timedelta
from fractions import Fraction

import pytest

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import PriceSourceKind
from kapataz.domain.catalog.price_proposal import PricePoint, PricePointOrigin, propose_price
from kapataz.domain.catalog.usual_price import MIN_SAMPLES, outliers, usual_price
from tests.evals.price_eval import (
    GROSS_FACTORS,
    concept_groups,
    evaluate,
    prefixes,
    seeded,
)

pytestmark = pytest.mark.req("RN-07")

TODAY = date(2026, 12, 10)


@pytest.fixture(scope="module")
def groups() -> list[list[Money]]:
    return concept_groups()


def _points(prices: list[Money] | tuple[Money, ...]) -> list[PricePoint]:
    return [
        PricePoint(
            unit_price=price,
            unit="ud",
            on=TODAY - timedelta(days=day),
            origin=PricePointOrigin.HISTORICAL_INVOICE,
        )
        for day, price in enumerate(prices)
    ]


def _shown(prices: list[Money]) -> tuple[Money, Money, Money, int] | None:
    """Lo que se enseña del precio habitual, sin contar las excluidas."""
    price = usual_price(prices)
    if price is None:  # pragma: no cover - los prefijos tienen 3 o más muestras
        return None
    return (price.median, price.minimum, price.maximum, price.sample_count)


@pytest.mark.owasp("LLM04")
def test_llm04_atipico_no_altera_mediana(groups):
    # Un error grosero o una factura envenenada queda fuera y no mueve el
    # precio que se propone ni su rango: solo suma una excluida. La única
    # excepción es el histórico que ya tenía un normal fuera (3 muestras,
    # 151,50 frente a 129,00 y 130,50): el sembrado lo recupera.
    moved = []
    for prices in prefixes(groups):
        for factor in ("0.01", "0.1", "10", "100"):
            poisoned = [*prices, seeded(prices, factor)]
            assert outliers(poisoned)[-1], (factor, len(prices))
            if not any(outliers(prices)) and _shown(poisoned) != _shown(list(prices)):
                moved.append((factor, len(prices)))
    assert moved == []


def test_deteccion_de_atipicos_y_precios_normales_excluidos(groups):
    result = evaluate(groups)

    assert result.groups == 40
    assert result.normal_samples == 5698
    # Precios normales excluidos por error: 1 de 5698 (0,02 %).
    assert result.false_exclusion_rate <= Fraction(1, 1000)
    for factor in ("0.01", "0.1", "2", "10", "100"):
        assert result.detection_rate(factor) == 1, factor
    # La mitad: con 3 muestras la sembrada es la cuarta y mueve la MAD (falla en 2 de 429).
    assert result.detection_rate("0.5") >= Fraction(99, 100)
    assert result.two_outliers[0] == result.two_outliers[1]


def test_el_margen_es_el_que_quita_los_normales_excluidos(groups):
    # Sin el margen del 15 %, el 1,9 % de los precios normales quedaba fuera.
    without = evaluate(groups, min_deviation=Fraction(0))
    chosen = evaluate(groups)
    assert without.false_exclusion_rate > Fraction(18, 1000)
    assert chosen.false_exclusions * 100 < without.false_exclusions
    # Y no se pierde detección de los groseros.
    assert all(
        chosen.detection_rate(factor) >= without.detection_rate(factor) for factor in GROSS_FACTORS
    )


def test_la_evaluacion_es_determinista(groups):
    assert evaluate(groups) == evaluate(concept_groups())


@pytest.mark.req("RN-06")
@pytest.mark.owasp("LLM09")
def test_llm09_precio_incluye_muestras_y_rango(groups):
    proposals = [propose_price(unit="ud", today=TODAY, points=_points(prices)) for prices in groups]
    medians = [p for p in proposals if p.source.kind is PriceSourceKind.HISTORY_MEDIAN]

    assert len(medians) == sum(1 for prices in groups if len(prices) >= MIN_SAMPLES)
    for proposal in medians:
        source = proposal.source
        assert source.sample_count is not None
        assert source.sample_count >= MIN_SAMPLES
        assert source.minimum is not None
        assert source.maximum is not None
        assert source.excluded_count is not None
        assert proposal.unit_price is not None
        assert source.minimum <= proposal.unit_price <= source.maximum


@pytest.mark.owasp("LLM09")
def test_llm09_pocas_muestras_avisa(groups):
    # Conceptos con 0, 1 y 2 muestras: aviso y sin propuesta (RN-07).
    short = [prices[:size] for prices in groups for size in range(MIN_SAMPLES)]
    for prices in short:
        proposal = propose_price(unit="ud", today=TODAY, points=_points(prices))
        assert proposal.unit_price is None
        assert proposal.source.kind is PriceSourceKind.NONE
        assert proposal.needs_more_samples == bool(prices)
