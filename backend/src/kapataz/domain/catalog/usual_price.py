"""Precio habitual de un concepto: mediana sin atípicos por MAD (RN-07, ADR-023).

Función pura sobre ``Money`` (Decimal), sin float (RN-01). Con las muestras:

1. Se calcula la mediana y la MAD (mediana de las desviaciones absolutas).
2. Con al menos ``MIN_SAMPLES`` muestras, es atípica la que cumple las dos
   condiciones:

   - su puntuación z modificada (0,6745 · |x − mediana| / MAD) pasa de
     ``MAD_THRESHOLD``. Si la MAD es cero (más de la mitad de las muestras
     tienen el mismo precio), cualquier diferencia la pasa;
   - se aleja de la mediana más de ``MIN_OUTLIER_DEVIATION`` (un 15 %).

   Con menos muestras la MAD no dice nada y no se excluye ninguna.
3. La mediana, el mínimo y el máximo son los de las muestras que quedan.

``is_reliable`` es falso con menos de ``MIN_SAMPLES`` muestras que cuentan:
se enseña con aviso y no se propone de forma automática (RN-07).

Cierre de ADR-023 (Bloque 7, evaluación 4.7 de ``docs/04``): el umbral 3,5
(el habitual de Iglewicz y Hoaglin) se confirma, y se añade el margen del
15 %. Sin él, con pocas muestras o con precios redondeados que se repiten,
la MAD sale casi cero y un precio un 5 % más caro quedaba fuera: en los
datos sintéticos, el 1,9 % de los precios normales. Con él, el 0,02 %, y se
siguen detectando todos los errores groseros sembrados (×0,1, ×2, ×10, ×100).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from kapataz.domain.billing.money import Money

# RN-07: con menos de 3 muestras se avisa y no se propone.
MIN_SAMPLES: Final = 3
# Puntuación z modificada a partir de la que una muestra es atípica (ADR-023).
MAD_THRESHOLD: Final = Fraction("3.5")
# Ningún profesional ve atípico un precio a menos de un 15 % del que suele
# cobrar: es la variación normal entre clientes, obras y años (ADR-023).
MIN_OUTLIER_DEVIATION: Final = Fraction(15, 100)
# Hace la MAD comparable con la desviación típica en una distribución normal.
_MAD_SCALE: Final = Fraction("0.6745")


@dataclass(frozen=True, slots=True, kw_only=True)
class UsualPrice:
    """Mediana, rango y número de las muestras que cuentan, y cuántas se excluyeron."""

    median: Money
    minimum: Money
    maximum: Money
    sample_count: int
    excluded_count: int

    @property
    def is_reliable(self) -> bool:
        """RN-07: con menos de 3 muestras se avisa y no se propone de forma automática."""
        return self.sample_count >= MIN_SAMPLES


def outliers(
    prices: Sequence[Money],
    *,
    threshold: Fraction = MAD_THRESHOLD,
    min_deviation: Fraction = MIN_OUTLIER_DEVIATION,
) -> tuple[bool, ...]:
    """Para cada precio, en el mismo orden, si es atípico por MAD.

    ``threshold`` y ``min_deviation`` solo cambian en la evaluación 4.7, que
    compara umbrales; la app usa siempre los de ADR-023.
    """
    if len(prices) < MIN_SAMPLES:
        return tuple(False for _ in prices)
    values = [price.as_fraction() for price in prices]
    center = _median(values)
    deviations = [abs(value - center) for value in values]
    spread = _median(deviations)
    margin = min_deviation * center
    return tuple(
        _MAD_SCALE * deviation > threshold * spread and deviation > margin
        for deviation in deviations
    )


def usual_price(prices: Sequence[Money]) -> UsualPrice | None:
    """El precio habitual de unas muestras, o None si no hay ninguna."""
    flags = outliers(prices)
    kept = [price for price, outlier in zip(prices, flags, strict=True) if not outlier]
    if not kept:
        return None
    return UsualPrice(
        median=Money.round(_median([price.as_fraction() for price in kept])),
        minimum=min(kept),
        maximum=max(kept),
        sample_count=len(kept),
        excluded_count=len(prices) - len(kept),
    )


def _median(values: Sequence[Fraction]) -> Fraction:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
