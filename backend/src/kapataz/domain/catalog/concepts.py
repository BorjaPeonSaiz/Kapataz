"""El mismo concepto y los conceptos frecuentes del histórico (ADR-023, RF-CF-02, D9).

**El mismo concepto** (cierre de ADR-023). Dos textos son el mismo concepto
del catálogo si coinciden sin mayúsculas, tildes, espacios de más ni la
puntuación del final («Punto de luz.» y «punto  de luz»). Es lo que dice si
una línea ya está en el catálogo y lo que agrupa las sugerencias. Las
muestras de precio usan otra regla, más amplia (todas las palabras, con la
búsqueda de ``precio_habitual``), porque ahí se busca lo que se cobró, no un
nombre que repetir.

**Conceptos frecuentes** (D9, Borja, 10/12/2026; ``docs/07`` §9.4): las
líneas facturadas de la ventana de P2 que se repiten al menos
``MIN_SAMPLES`` veces con el mismo concepto y una unidad compatible, y que
aún no están en el catálogo (ni activos ni archivados: archivar uno es
decir que no se quiere) ni se han descartado (``DismissedSuggestion``, para
siempre en la cuenta). Solo son candidatos: el precio y su respaldo los
pone quien llama con la misma propuesta que el editor, y no se crea nada
hasta que el usuario lo acepta.
"""

import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final, Self

from kapataz.domain.catalog.model import (
    MAX_CONCEPT_LENGTH,
    CatalogItem,
    InvalidCatalogItemError,
    is_unit_text,
)
from kapataz.domain.catalog.price_proposal import PricePoint, sample_window_start
from kapataz.domain.catalog.units import normalize_unit, units_compatible
from kapataz.domain.catalog.usual_price import MIN_SAMPLES
from kapataz.domain.text import is_trimmed_text

# Puntuación que se escribe al final de un concepto sin cambiarlo.
_TRAILING_PUNCTUATION: Final = ".,;:-"


def concept_key(text: str) -> str:
    """El concepto en la forma en que se compara: minúsculas, sin tildes ni espacios de más."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(plain.split()).rstrip(_TRAILING_PUNCTUATION).rstrip()


def same_concept(first: str, second: str) -> bool:
    return concept_key(first) == concept_key(second)


def find_concept(descriptions: Sequence[str], concept: str) -> int | None:
    """La posición (desde 0) de la línea que es ``concept``, o None si no se sabe cuál.

    Primero, la única que es el mismo concepto. Si no hay ninguna, la única que
    contiene todas sus palabras, en cualquier orden («luz» no basta si hay dos
    puntos de luz). Con duda, ninguna: no se adivina. La usa el agente, que
    nombra las líneas de un presupuesto o de una factura sin verlas.
    """
    same = [n for n, text in enumerate(descriptions) if same_concept(text, concept)]
    if len(same) == 1:
        return same[0]
    if same:
        return None
    words = set(concept_key(concept).split())
    if not words:
        return None
    containing = [
        n for n, text in enumerate(descriptions) if words <= set(concept_key(text).split())
    ]
    return containing[0] if len(containing) == 1 else None


@dataclass(frozen=True, slots=True, kw_only=True)
class ConceptLine:
    """Una línea facturada: su concepto tal como se escribió y su muestra de precio."""

    description: str = field(repr=False)
    point: PricePoint


@dataclass(frozen=True, slots=True, kw_only=True)
class FrequentConcept:
    """Un concepto que se repite en el histórico y no está en el catálogo.

    ``concept`` y ``unit`` son los de la línea más reciente, tal como los
    escribió el profesional; ``unit`` es None si ninguna línea la trae (las
    facturas emitidas no la guardan) y entonces la elige el usuario.
    """

    concept: str = field(repr=False)
    unit: str | None = field(repr=False)
    line_count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class DismissedSuggestion:
    """Una sugerencia que el usuario descartó, en la forma en que se compara.

    No vuelve a salir aunque se escriba con otras mayúsculas o tildes. Con
    otra unidad sí es otra sugerencia; sin unidad, vale para todas.
    """

    concept_key: str = field(repr=False)
    unit: str | None

    @classmethod
    def of(cls, concept: str, unit: str | None) -> Self:
        key = concept_key(concept)
        if not key:
            raise InvalidCatalogItemError("El concepto está vacío.")
        return cls(concept_key=key, unit=normalize_unit(unit))


def frequent_concepts(
    lines: Iterable[ConceptLine],
    *,
    today: date,
    catalog: Iterable[CatalogItem],
    limit: int,
    dismissed: Iterable[DismissedSuggestion] = (),
) -> tuple[FrequentConcept, ...]:
    """Los conceptos con al menos ``MIN_SAMPLES`` líneas, sin los del catálogo ni los descartados.

    Del que más se repite al que menos (y por concepto para desempatar, así
    que el orden de entrada no importa), como mucho ``limit``. Una línea sin
    unidad cuenta para cada unidad del concepto, igual que en las muestras
    de precio (``units_compatible``).
    """
    start = sample_window_start(today)
    groups: dict[str, list[ConceptLine]] = defaultdict(list)
    for line in lines:
        key = concept_key(line.description)
        if key and start <= line.point.on <= today:
            groups[key].append(line)
    known: list[tuple[str, str | None]] = [
        *((concept_key(item.concept), item.unit) for item in catalog),
        *((entry.concept_key, entry.unit) for entry in dismissed),
    ]
    found = [
        candidate
        for key, group in groups.items()
        for candidate in _candidates(key, group)
        if not any(
            key == item_key and units_compatible(unit, candidate.unit) for item_key, unit in known
        )
    ]
    found.sort(key=lambda candidate: (-candidate.line_count, concept_key(candidate.concept)))
    return tuple(found[:limit])


def _candidates(key: str, group: Sequence[ConceptLine]) -> list[FrequentConcept]:
    recent = sorted(group, key=lambda line: (line.point.on, line.point.unit_price), reverse=True)
    concept = " ".join(recent[0].description.split())
    if not is_trimmed_text(concept, MAX_CONCEPT_LENGTH) or not key:
        return []
    units = Counter(
        unit for unit in (normalize_unit(line.point.unit) for line in recent) if unit is not None
    )
    without_unit = sum(1 for line in recent if normalize_unit(line.point.unit) is None)
    if not units:
        if without_unit < MIN_SAMPLES:
            return []
        return [FrequentConcept(concept=concept, unit=None, line_count=without_unit)]
    found: list[FrequentConcept] = []
    for unit, count in sorted(units.items()):
        written = _written_unit(recent, unit)
        if count + without_unit >= MIN_SAMPLES and written is not None:
            found.append(
                FrequentConcept(concept=concept, unit=written, line_count=count + without_unit)
            )
    return found


def _written_unit(recent: Sequence[ConceptLine], unit: str) -> str | None:
    """La unidad como la escribió el profesional la última vez, o None si no cabe en el catálogo."""
    for line in recent:
        raw = line.point.unit
        if raw is not None and normalize_unit(raw) == unit:
            written = " ".join(raw.split())
            return written if is_unit_text(written) else None
    return None  # pragma: no cover - el grupo tiene al menos una línea con esa unidad
