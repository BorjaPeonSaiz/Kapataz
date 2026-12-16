"""Evaluación 4.7 de ``docs/04``: umbral de la MAD y atípicos sembrados (ADR-023, RN-07).

Sin Claude ni red: 0 €. Determinista, así que corre en el CI y una segunda
ejecución da lo mismo (§3.8).

**Muestras.** Las líneas de las facturas del generador del Bloque 3
(``build_dataset`` con la semilla de ``samples/``), sin generar los PDF de
ADR-020. Cada grupo es un concepto del catálogo de referencia del profesional
con su unidad: es la verdad de «el mismo concepto», sin depender de la
búsqueda de texto. Dentro del grupo, por fecha, que es como crece el
histórico de una cuenta.

**Métricas** (sobre cada prefijo de 3 o más muestras de cada grupo, para
medir también los históricos cortos, que es donde la MAD es frágil):

- *precios normales excluidos*: muestras del generador marcadas como
  atípicas, sobre el total. El generador varía el precio de −8 % a +10 % y lo
  sube un 3 % el segundo año: ninguna es un error.
- *detección*: se añade al prefijo un atípico sembrado (la mediana por un
  factor conocido) y se mira si queda fuera. Los factores groseros son los
  errores de verdad: coma desplazada (×0,01, ×100), un cero de más o de
  menos (×0,1, ×10), la mitad o el doble. ×0,7 y ×1,3 son ambiguos (un
  trabajo especial, un descuento puntual): se miden, sin umbral.
- *dos atípicos a la vez*: ×10 y ×0,1 en el mismo prefijo; los dos fuera.

``PYTHONPATH=tools uv run python -m tests.evals.price_eval`` (desde ``backend/``)
imprime la tabla de umbrales de ``docs/04`` §7.8.
"""

import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING, Final

from kapataz.domain.billing.money import Money
from kapataz.domain.catalog.usual_price import (
    MAD_THRESHOLD,
    MIN_OUTLIER_DEVIATION,
    MIN_SAMPLES,
    outliers,
)
from synthetic.build import DEFAULT_SEED, build_dataset

if TYPE_CHECKING:
    from datetime import date

GROSS_FACTORS: Final = ("0.01", "0.1", "0.5", "2", "10", "100")
AMBIGUOUS_FACTORS: Final = ("0.7", "1.3")
THRESHOLDS: Final = ("2.5", "3", "3.5", "4", "5")
MIN_DEVIATIONS: Final = ("0", "0.10", "0.15", "0.20")


@dataclass(frozen=True, slots=True)
class PriceEval:
    """Lo que mide una configuración (umbral de la MAD y margen mínimo)."""

    threshold: Fraction
    min_deviation: Fraction
    groups: int
    normal_samples: int
    false_exclusions: int
    # Factor → (detectados, sembrados).
    detection: Mapping[str, tuple[int, int]]
    two_outliers: tuple[int, int]

    @property
    def false_exclusion_rate(self) -> Fraction:
        return Fraction(self.false_exclusions, self.normal_samples)

    def detection_rate(self, factor: str) -> Fraction:
        detected, seeded = self.detection[factor]
        return Fraction(detected, seeded)


def concept_groups(seed: int = DEFAULT_SEED) -> list[list[Money]]:
    """Precios de las facturas del generador, por profesional, concepto y unidad, por fecha."""
    dated: dict[tuple[str, str | None, str], list[tuple[date, Money]]] = defaultdict(list)
    for professional in build_dataset(seed).professionals:
        trade = professional.professional.trade.value
        for invoice in professional.invoices:
            for line in invoice.lines:
                dated[(trade, line.catalog_key, line.unit)].append(
                    (invoice.issue_date, Money(line.unit_price))
                )
    return [
        [price for _, price in sorted(items, key=lambda item: item[0])]
        for _, items in sorted(dated.items())
    ]


def median(prices: Sequence[Money]) -> Fraction:
    ordered = sorted(price.as_fraction() for price in prices)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def seeded(prices: Sequence[Money], factor: str) -> Money:
    """El atípico sembrado: la mediana del prefijo por ``factor``, en céntimos."""
    return Money.round(median(prices) * Fraction(factor))


def prefixes(groups: Sequence[Sequence[Money]]) -> list[Sequence[Money]]:
    """Cada histórico de 3 o más muestras por el que pasa un grupo al crecer."""
    return [group[:size] for group in groups for size in range(MIN_SAMPLES, len(group) + 1)]


def evaluate(
    groups: Sequence[Sequence[Money]],
    *,
    threshold: Fraction = MAD_THRESHOLD,
    min_deviation: Fraction = MIN_OUTLIER_DEVIATION,
) -> PriceEval:
    def flags(prices: Sequence[Money]) -> tuple[bool, ...]:
        return outliers(prices, threshold=threshold, min_deviation=min_deviation)

    normal = excluded = 0
    detection: dict[str, list[int]] = {
        factor: [0, 0] for factor in (*GROSS_FACTORS, *AMBIGUOUS_FACTORS)
    }
    two = [0, 0]
    for prices in prefixes(groups):
        normal += len(prices)
        excluded += sum(flags(prices))
        for factor, counts in detection.items():
            counts[0] += flags([*prices, seeded(prices, factor)])[-1]
            counts[1] += 1
        both = flags([*prices, seeded(prices, "10"), seeded(prices, "0.1")])
        two[0] += both[-1] and both[-2]
        two[1] += 1
    return PriceEval(
        threshold=threshold,
        min_deviation=min_deviation,
        groups=len(groups),
        normal_samples=normal,
        false_exclusions=excluded,
        detection={factor: (counts[0], counts[1]) for factor, counts in detection.items()},
        two_outliers=(two[0], two[1]),
    )


def _pct(value: Fraction) -> str:
    return f"{float(value) * 100:.2f} %".replace(".", ",")


def table() -> list[str]:
    """La tabla de ``docs/04`` §7.8: cada umbral y cada margen, en Markdown."""
    groups = concept_groups()
    factors = (*GROSS_FACTORS, *AMBIGUOUS_FACTORS)
    rows = [
        f"Semilla {DEFAULT_SEED}: {len(groups)} grupos, {sum(map(len, groups))} líneas",
        "| Umbral | Margen | Normales excluidos | "
        + " | ".join(f"×{factor}" for factor in factors)
        + " | Dos a la vez |",
    ]
    for margin in MIN_DEVIATIONS:
        for threshold in THRESHOLDS:
            result = evaluate(groups, threshold=Fraction(threshold), min_deviation=Fraction(margin))
            cells = " | ".join(_pct(result.detection_rate(factor)) for factor in factors)
            rows.append(
                f"| {threshold} | {margin} | {result.false_exclusions}/{result.normal_samples} "
                f"({_pct(result.false_exclusion_rate)}) | {cells} | "
                f"{_pct(Fraction(*result.two_outliers))} |"
            )
    return rows


if __name__ == "__main__":  # pragma: no cover - salida para docs/04
    sys.stdout.write("\n".join(table()) + "\n")
