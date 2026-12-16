"""Las muestras de precio de un concepto, con la ventana y el tope de P2 (ADR-023).

Una sola lectura para el chat (``precio_habitual``), el editor (la propuesta
de cada línea) y las sugerencias del catálogo, para que los tres den la
misma cifra con el mismo concepto y la misma unidad.

- **El mismo concepto** (D4, cierre de ADR-023): las líneas cuyo concepto
  tiene todas las palabras pedidas, con la búsqueda de texto en español sin
  acentos del puerto. Sin embeddings: el precio de «punto de luz» no puede
  salir de líneas que solo se le parecen.
- **Ventana y tope** (P2): la consulta ya filtra desde el primer día de la
  ventana, y el dominio (``select_samples``) vuelve a filtrar, quita las de
  otra unidad y se queda con las ``MAX_PRICE_SAMPLES`` más recientes. Se lee
  más que el tope porque el filtro de unidad va después, en el dominio.
"""

from dataclasses import dataclass
from datetime import date
from typing import Final

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.billing_queries import PriceSample, SourceKind
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.catalog.model import is_unit_text
from kapataz.domain.catalog.price_proposal import (
    MAX_PRICE_SAMPLES,
    PricePoint,
    PricePointOrigin,
    sample_window_start,
    select_samples,
)
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date

# Las líneas que se leen como mucho para un concepto. Si se llega, puede haber
# más en la ventana y se dice (``capped``), como con el tope del dominio.
PRICE_SAMPLE_FETCH_LIMIT: Final = 5 * MAX_PRICE_SAMPLES

_ORIGINS: Final = {
    SourceKind.ISSUED_INVOICE: PricePointOrigin.ISSUED_INVOICE,
    SourceKind.HISTORICAL_INVOICE: PricePointOrigin.HISTORICAL_INVOICE,
}


class InvalidUnitError(ApplicationError):
    """La unidad pedida está vacía, tiene espacios en los bordes o pasa de 20 caracteres."""

    slug = "unidad-no-valida"


def require_unit_text(unit: str | None) -> None:
    if unit is not None and not is_unit_text(unit):
        raise InvalidUnitError("La unidad no es válida.")


@dataclass(frozen=True, slots=True, kw_only=True)
class ConceptSamples:
    """Las muestras que cuentan, de la más reciente a la más antigua, con su cita.

    ``capped``: había más líneas que cuentan y las más antiguas se quedaron
    fuera (P2).
    """

    selected: tuple[PriceSample, ...]
    points: tuple[PricePoint, ...]
    capped: bool


def today_in_spain(clock: Clock) -> date:
    """«Hoy» de la ventana de P2: la fecha de España del ``Clock``."""
    return spain_date(clock.now())


def price_point(sample: PriceSample) -> PricePoint:
    """La muestra del dominio de una línea facturada (solo facturas, D4)."""
    origin = _ORIGINS.get(sample.ref.kind)
    if origin is None:
        # El puerto solo devuelve facturas; un presupuesto aquí es un error de programación.
        msg = "Una muestra de precio sale de una factura, nunca de un presupuesto."
        raise ValueError(msg)
    return PricePoint(
        unit_price=sample.unit_price,
        unit=sample.unit,
        on=sample.ref.issue_date,
        origin=origin,
    )


async def concept_samples(
    uow: UnitOfWork, concept: str, *, unit: str | None, today: date
) -> ConceptSamples:
    """Las muestras de ``concept`` que cuentan con la unidad ``unit`` (None, cualquiera)."""
    require_unit_text(unit)
    fetched = await uow.billing_queries.price_samples(
        " ".join(concept.split()),
        since=sample_window_start(today),
        limit=PRICE_SAMPLE_FETCH_LIMIT,
    )
    numbered = [(index, sample, price_point(sample)) for index, sample in enumerate(fetched)]
    selection = select_samples(numbered, _point_of, unit=unit, today=today)
    # Cuáles cuentan lo decide el dominio; se citan en el orden del puerto
    # (fecha, origen y número), que desempata igual que el resto de consultas.
    chosen = sorted(selection.selected, key=lambda item: item[0])
    return ConceptSamples(
        selected=tuple(sample for _, sample, _ in chosen),
        points=tuple(point for _, _, point in chosen),
        capped=selection.capped or len(fetched) >= PRICE_SAMPLE_FETCH_LIMIT,
    )


def _point_of(item: tuple[int, PriceSample, PricePoint]) -> PricePoint:
    return item[2]
