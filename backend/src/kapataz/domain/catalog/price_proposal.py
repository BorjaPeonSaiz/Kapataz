"""Precio que se propone para una línea de presupuesto, con su origen (RN-06, RN-07, ADR-023).

Función pura (``propose_price``). Quien llama trae los candidatos ya
buscados en la cuenta (RN-10): el presupuesto parecido que pidió el usuario,
el concepto del catálogo que encaja y las muestras del histórico. Aquí solo
se decide cuál gana y con qué muestras se calcula la mediana.

Decisiones de Borja (10/12/2026, fase 1 del Bloque 7):

- **Prioridad de orígenes (P1):** presupuesto parecido pedido de forma
  explícita > catálogo > mediana del histórico > sin precio.
- **Muestras (P2):** las ``MAX_PRICE_SAMPLES`` más recientes de los últimos
  ``SAMPLE_WINDOW_MONTHS`` meses. Un precio de hace cinco años no es lo que
  cobra hoy el profesional, y un concepto muy repetido no carga años de líneas.
- **Mínimo (RN-07):** con menos de ``MIN_SAMPLES`` muestras que cuentan, tras
  quitar los atípicos, no se propone la mediana; se enseña con aviso.
- **Solo facturas** (D4): emitidas ordinarias y del histórico aprobado
  (RN-08). Un presupuesto es una oferta, no lo que se cobró, y no es muestra:
  por eso ``PricePointOrigin`` no tiene presupuestos.
- **Unidad:** solo cuentan las muestras de una unidad compatible
  (``units.units_compatible``). Lo mismo vale para el catálogo y el
  presupuesto parecido: un precio por metro no vale para una línea por unidad.

Qué es «el mismo concepto» lo decide quien busca los candidatos (cierre de
ADR-023, ``application/use_cases/prices``): las muestras son las líneas
cuyo concepto tiene todas las palabras del de la línea, con la búsqueda de
texto de ``precio_habitual`` (D4); el catálogo, el concepto elegido o el
que se llama igual sin distinguir mayúsculas; el presupuesto parecido, la
línea que se cita.
"""

import calendar
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Final
from uuid import UUID

from kapataz.domain.billing.errors import InvalidQuoteError
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import PriceReferenceKind, PriceSource, PriceSourceKind
from kapataz.domain.catalog.model import CatalogItem
from kapataz.domain.catalog.units import units_compatible
from kapataz.domain.catalog.usual_price import UsualPrice, usual_price

# P2 (Borja, 10/12/2026).
SAMPLE_WINDOW_MONTHS: Final = 36
MAX_PRICE_SAMPLES: Final = 200

_MONTHS_PER_YEAR: Final = 12


class PricePointOrigin(StrEnum):
    """De qué factura sale una muestra: nunca de un presupuesto (D4)."""

    ISSUED_INVOICE = "issued_invoice"
    HISTORICAL_INVOICE = "historical_invoice"


@dataclass(frozen=True, slots=True, kw_only=True)
class PricePoint:
    """Una muestra del precio de un concepto: el unitario facturado, su unidad y su fecha.

    El precio es el unitario antes del descuento de la línea (ADR-023): el
    descuento es de ese cliente, no del concepto.
    """

    unit_price: Money
    unit: str | None
    on: date
    origin: PricePointOrigin

    def __post_init__(self) -> None:
        if not self.unit_price.is_positive():
            # Una línea que resta (fase anterior, abono) no es un precio.
            raise InvalidQuoteError("Una muestra de precio es mayor que cero.")


@dataclass(frozen=True, slots=True, kw_only=True)
class SimilarQuotePrice:
    """El precio de la línea de un presupuesto parecido que el usuario pide usar (P1)."""

    reference_kind: PriceReferenceKind
    quote_id: UUID
    unit_price: Money
    unit: str | None

    def __post_init__(self) -> None:
        if self.reference_kind is PriceReferenceKind.CATALOG_ITEM:
            raise InvalidQuoteError("Un presupuesto parecido es de la app o del histórico.")
        if not self.unit_price.is_positive():
            raise InvalidQuoteError("El precio de un presupuesto parecido es mayor que cero.")


@dataclass(frozen=True, slots=True, kw_only=True)
class PriceProposal:
    """El precio propuesto y de dónde sale (RN-06), con el precio habitual para enseñarlo.

    - ``usual``: la mediana de las muestras que cuentan, aunque no gane o no
      llegue al mínimo; la pantalla la enseña con su rango y su número.
    - ``considered_samples``: muestras de la ventana y la unidad, antes de
      quitar atípicos (``usual.excluded_count`` dice cuántas se quitaron).
    - ``unit_mismatch``: orígenes preferentes que se saltaron porque su unidad
      no era la de la línea, para explicarlo en vez de callarlo.
    """

    unit_price: Money | None
    source: PriceSource
    usual: UsualPrice | None
    considered_samples: int
    unit_mismatch: tuple[PriceSourceKind, ...] = ()

    def __post_init__(self) -> None:
        if (self.unit_price is None) != (self.source.kind is PriceSourceKind.NONE):
            raise InvalidQuoteError("Una propuesta sin origen va sin precio (RN-06).")

    @property
    def needs_more_samples(self) -> bool:
        """RN-07: hay muestras, pero menos de las que hacen falta para proponer la mediana."""
        return (
            self.source.kind is PriceSourceKind.NONE
            and self.usual is not None
            and not self.usual.is_reliable
        )


def sample_window_start(today: date) -> date:
    """Primer día que cuenta: el mismo día de hace ``SAMPLE_WINDOW_MONTHS`` meses.

    Si ese mes es más corto (un 31 o un 29 de febrero), el último día del mes.
    La consulta que trae las muestras puede usar la misma fecha para no leer
    de más; el resultado es el mismo porque aquí se vuelve a filtrar.
    """
    months = today.year * _MONTHS_PER_YEAR + today.month - 1 - SAMPLE_WINDOW_MONTHS
    year, month = divmod(months, _MONTHS_PER_YEAR)
    month += 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))


@dataclass(frozen=True, slots=True)
class SampleSelection[T]:
    """Las muestras que cuentan, de la más reciente a la más antigua.

    ``capped`` dice si había más de ``MAX_PRICE_SAMPLES`` en la ventana y la
    unidad: las más antiguas se quedaron fuera (P2).
    """

    selected: tuple[T, ...]
    capped: bool


def select_samples[T](
    items: Iterable[T],
    point_of: Callable[[T], PricePoint],
    *,
    unit: str | None,
    today: date,
) -> SampleSelection[T]:
    """Las muestras que cuentan (P2): de la ventana, de una unidad compatible, las más recientes.

    Genérica para que quien llama conserve de qué documento sale cada muestra
    (la cita de RF-CO-03) sin repetir aquí la regla. El orden de desempate
    (fecha y después precio) no depende del orden de entrada, así que la
    mediana tampoco.
    """
    start = sample_window_start(today)
    eligible = [
        item
        for item in items
        if start <= point_of(item).on <= today and units_compatible(point_of(item).unit, unit)
    ]
    eligible.sort(key=lambda item: (point_of(item).on, point_of(item).unit_price), reverse=True)
    return SampleSelection(
        selected=tuple(eligible[:MAX_PRICE_SAMPLES]),
        capped=len(eligible) > MAX_PRICE_SAMPLES,
    )


def select_price_points(
    points: Iterable[PricePoint], *, unit: str | None, today: date
) -> tuple[PricePoint, ...]:
    """Las muestras que cuentan (``select_samples`` sobre las muestras sin más)."""
    return select_samples(points, _itself, unit=unit, today=today).selected


def _itself(point: PricePoint) -> PricePoint:
    return point


def propose_price(
    *,
    unit: str | None,
    today: date,
    points: Sequence[PricePoint],
    catalog_item: CatalogItem | None = None,
    similar_quote: SimilarQuotePrice | None = None,
) -> PriceProposal:
    """El precio de una línea con su origen, según la prioridad de P1.

    ``today`` es la fecha de España del ``Clock``. ``catalog_item`` es el
    concepto que encaja con la línea, si lo hay; sin precio de referencia no
    propone nada. ``similar_quote`` solo llega si el usuario lo pidió.
    """
    selected = select_price_points(points, unit=unit, today=today)
    usual = usual_price([point.unit_price for point in selected])
    skipped: list[PriceSourceKind] = []
    if similar_quote is not None:
        if units_compatible(similar_quote.unit, unit):
            return PriceProposal(
                unit_price=similar_quote.unit_price,
                source=PriceSource.similar_quote(
                    similar_quote.reference_kind, similar_quote.quote_id
                ),
                usual=usual,
                considered_samples=len(selected),
            )
        skipped.append(PriceSourceKind.SIMILAR_QUOTE)
    if (
        catalog_item is not None
        and catalog_item.is_active
        and catalog_item.reference_price is not None
    ):
        if units_compatible(catalog_item.unit, unit):
            return PriceProposal(
                unit_price=catalog_item.reference_price,
                source=PriceSource.catalog(catalog_item.id),
                usual=usual,
                considered_samples=len(selected),
                unit_mismatch=tuple(skipped),
            )
        skipped.append(PriceSourceKind.CATALOG)
    if usual is not None and usual.is_reliable:
        return PriceProposal(
            unit_price=usual.median,
            source=PriceSource.history_median(usual),
            usual=usual,
            considered_samples=len(selected),
            unit_mismatch=tuple(skipped),
        )
    return PriceProposal(
        unit_price=None,
        source=PriceSource.none(),
        usual=usual,
        considered_samples=len(selected),
        unit_mismatch=tuple(skipped),
    )
