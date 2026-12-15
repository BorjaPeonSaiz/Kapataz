"""Proponer el precio de las líneas de un presupuesto (RF-PR-02, RN-06, RN-07, ADR-023).

Una sola regla para el editor (``GET /api/prices/proposal`` y «usar la
propuesta» al guardar una línea) y para el ejecutor de
``proponer_presupuesto`` (fase 2.5): los dos dan el mismo precio con el
mismo origen. El precio lo decide el dominio (``propose_price``, P1); aquí
solo se buscan los candidatos en la cuenta fijada (RN-10). El LLM nunca
calcula un importe: como mucho pide una línea y, si el usuario lo dijo, el
presupuesto parecido del que sale.

Candidatos de cada línea (cierre de ADR-023, «el mismo concepto»):

- **Presupuesto parecido**, solo si se pide (P1): la línea ``position`` de
  un presupuesto de la app (la versión que vio el cliente o, si no se ha
  enviado, la actual) o de un presupuesto del histórico aprobado. Del
  histórico, ``reference_id`` es el documento importado, como en las citas
  de las consultas (``SourceRef``): lo que se abre al citarlo es su PDF. Si
  la línea citada no tiene precio, no se puede usar y se dice
  (``similar_quote_unpriced``).
- **Catálogo**: el concepto elegido (``catalog_item_id``) o, si no se elige,
  el activo que se llama igual (``concepts.same_concept``). Con otra unidad
  no se usa, y la propuesta lo dice (``unit_mismatch``). Si encajan varios,
  ninguno: no se adivina.
- **Mediana del histórico**: las muestras de ``samples.concept_samples``.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final
from uuid import UUID

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.prices.samples import (
    concept_samples,
    require_unit_text,
    today_in_spain,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.line_item import MAX_LINE_DESCRIPTION_LENGTH
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import PriceReferenceKind
from kapataz.domain.catalog.concepts import same_concept
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId
from kapataz.domain.catalog.price_proposal import PriceProposal, SimilarQuotePrice, propose_price
from kapataz.domain.catalog.units import units_compatible
from kapataz.domain.clock import Clock
from kapataz.domain.documents.historical import HistoricalQuote
from kapataz.domain.documents.ids import SourceDocumentId

# Las líneas de un presupuesto (``quotes.common.MAX_QUOTE_LINES``): no se
# importa de allí porque ``quotes.common`` usa este módulo.
MAX_PROPOSED_LINES: Final = 200
# Un catálogo de oficio tiene decenas o cientos de conceptos
# (``catalog.list_catalog_items.MAX_CATALOG_ITEMS``).
_CATALOG_LIMIT: Final = 500


class LineCatalogItemNotFoundError(ApplicationError):
    """Una línea cita un concepto que no está en la cuenta: dato de la petición, 422."""

    slug = "concepto-de-linea-no-encontrado"


class SimilarQuoteNotFoundError(ApplicationError):
    """El presupuesto parecido, o esa línea suya, no existe en la cuenta (RN-10)."""

    slug = "presupuesto-parecido-no-encontrado"


class TooManyProposedLinesError(ApplicationError):
    slug = "demasiadas-lineas"


@dataclass(frozen=True, slots=True, kw_only=True)
class SimilarQuoteLine:
    """La línea de un presupuesto parecido que el usuario pidió usar (P1).

    ``position`` cuenta desde 1, en el orden del documento.
    """

    reference_kind: PriceReferenceKind
    reference_id: UUID
    position: int

    def __post_init__(self) -> None:
        if self.reference_kind is PriceReferenceKind.CATALOG_ITEM:
            msg = "Un presupuesto parecido es de la app o del histórico."
            raise ValueError(msg)
        if self.position < 1:
            msg = "Las líneas se cuentan desde 1."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class LinePriceRequest:
    """Lo que se sabe de una línea para proponer su precio: concepto, unidad y candidatos."""

    description: str = field(repr=False)
    unit: str | None = None
    catalog_item_id: CatalogItemId | None = None
    similar_quote: SimilarQuoteLine | None = None

    def __post_init__(self) -> None:
        if not 1 <= len(self.description.strip()) <= MAX_LINE_DESCRIPTION_LENGTH:
            msg = f"El concepto tiene de 1 a {MAX_LINE_DESCRIPTION_LENGTH} caracteres."
            raise ValueError(msg)
        require_unit_text(self.unit)


@dataclass(frozen=True, slots=True, kw_only=True)
class LinePriceProposal:
    """El precio propuesto de una línea y lo que hace falta para explicarlo.

    ``catalog_item`` es el concepto del catálogo que se tuvo en cuenta, gane
    o no (para la marca de material de la línea, por ejemplo).
    """

    proposal: PriceProposal
    catalog_item: CatalogItem | None
    similar_quote_unpriced: bool = False


async def propose_line_prices(
    uow: UnitOfWork, requests: Sequence[LinePriceRequest], *, today: date
) -> tuple[LinePriceProposal, ...]:
    """El precio de cada línea, en la cuenta fijada en ``uow`` y en su transacción.

    Es la pieza que reutilizan los casos de uso que guardan líneas (el
    borrador del editor y el ejecutor del agente), para proponer dentro de
    la misma transacción en la que se guarda.
    """
    catalog: tuple[CatalogItem, ...] | None = None
    proposals: list[LinePriceProposal] = []
    for request in requests:
        if request.catalog_item_id is not None:
            item = await uow.catalog.get(request.catalog_item_id)
            if item is None:
                raise LineCatalogItemNotFoundError("El concepto de la línea no existe.")
        else:
            if catalog is None:
                catalog = await uow.catalog.list_items(
                    archived=False, search=None, limit=_CATALOG_LIMIT
                )
            item = _named_item(catalog, request)
        similar, unpriced = await _similar_quote(uow, request.similar_quote)
        samples = await concept_samples(uow, request.description, unit=request.unit, today=today)
        proposal = propose_price(
            unit=request.unit,
            today=today,
            points=samples.points,
            catalog_item=item,
            similar_quote=similar,
        )
        proposals.append(
            LinePriceProposal(proposal=proposal, catalog_item=item, similar_quote_unpriced=unpriced)
        )
    return tuple(proposals)


def _named_item(catalog: Sequence[CatalogItem], request: LinePriceRequest) -> CatalogItem | None:
    """El concepto que se llama igual; con otra unidad también, para que se diga por qué no vale."""
    named = [item for item in catalog if same_concept(item.concept, request.description)]
    compatible = [item for item in named if units_compatible(item.unit, request.unit)]
    if len(compatible) == 1:
        return compatible[0]
    return named[0] if len(named) == 1 else None


async def find_similar_lines(
    uow: UnitOfWork,
    reference_kind: PriceReferenceKind,
    reference_id: UUID,
    wanted: Sequence[tuple[str, str | None]],
) -> tuple[SimilarQuoteLine | None, ...]:
    """Qué línea del presupuesto citado es cada concepto de ``wanted`` (concepto y unidad).

    Solo la que se llama igual (``same_concept``). Con varias, la única de una
    unidad compatible; si sigue habiendo duda, ninguna: no se adivina.
    """
    lines = await _cited_lines(uow, reference_kind, reference_id)
    found: list[SimilarQuoteLine | None] = []
    for description, unit in wanted:
        named = [
            n for n, line in enumerate(lines, 1) if same_concept(line.description, description)
        ]
        if len(named) > 1:
            named = [n for n in named if units_compatible(lines[n - 1].unit, unit)]
        found.append(
            SimilarQuoteLine(
                reference_kind=reference_kind, reference_id=reference_id, position=named[0]
            )
            if len(named) == 1
            else None
        )
    return tuple(found)


async def _similar_quote(
    uow: UnitOfWork, cited: SimilarQuoteLine | None
) -> tuple[SimilarQuotePrice | None, bool]:
    if cited is None:
        return None, False
    lines = await _cited_lines(uow, cited.reference_kind, cited.reference_id)
    if cited.position > len(lines):
        raise SimilarQuoteNotFoundError("El presupuesto parecido no existe.")
    line = lines[cited.position - 1]
    price, unit = line.unit_price, line.unit
    if price is None or not price.is_positive():
        # Una línea sin precio (o a 0) no es un precio que repetir.
        return None, True
    similar = SimilarQuotePrice(
        reference_kind=cited.reference_kind,
        quote_id=cited.reference_id,
        unit_price=price,
        unit=unit,
    )
    return similar, False


@dataclass(frozen=True, slots=True)
class _CitedLine:
    description: str = field(repr=False)
    unit: str | None
    unit_price: Money | None


async def _cited_lines(
    uow: UnitOfWork, kind: PriceReferenceKind, reference_id: UUID
) -> tuple[_CitedLine, ...]:
    if kind is PriceReferenceKind.QUOTE:
        quote = await uow.quotes.get(QuoteId(reference_id))
        if quote is not None:
            # La versión que vio el cliente; si no se ha enviado, la que se edita.
            version = quote.last_sent_version or quote.current_version
            return tuple(_CitedLine(i.description, i.unit, i.unit_price) for i in version.lines)
    else:
        historical = await uow.historical.get_for_document(SourceDocumentId(reference_id))
        if isinstance(historical, HistoricalQuote):
            return tuple(_CitedLine(i.description, i.unit, i.unit_price) for i in historical.lines)
    raise SimilarQuoteNotFoundError("El presupuesto parecido no existe.")


class ProposeQuoteLines:
    """Propone el precio de unas líneas sin guardar nada (el editor y el agente las enseñan)."""

    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self, tenant_id: TenantId, requests: Sequence[LinePriceRequest]
    ) -> tuple[LinePriceProposal, ...]:
        if len(requests) > MAX_PROPOSED_LINES:
            msg = f"Un presupuesto tiene como mucho {MAX_PROPOSED_LINES} líneas."
            raise TooManyProposedLinesError(msg)
        today = today_in_spain(self._clock)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await propose_line_prices(uow, requests, today=today)
