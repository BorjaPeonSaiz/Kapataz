"""El presupuesto que propone el agente: lo que enseña la tarjeta y lo que se firma (D5, RF-PR-02).

``propose_quote`` convierte lo que pide el modelo (cliente, asunto y líneas
con su cantidad, **sin precios**) en un ``QuoteProposal``: los precios los
pone la misma regla que el editor (``propose_line_prices``, ADR-023) y los
importes, el dominio (RN-02). No escribe nada.

- **La carga firmada** (``to_payload`` y ``read_proposal``) lleva todo lo que
  enseña la tarjeta: título y resumen en llano, cliente, líneas con su precio
  y su origen. La tarjeta se pinta desde ella, nunca desde el texto del
  modelo (S6-15), y el ejecutor la compara con el estado actual al confirmar.
  Los importes van como texto, nunca en ``float``.
- **Cliente nuevo** (P5): solo con el nombre y solo si ningún cliente de la
  cuenta se llama parecido (``has_similar_customer``); si lo hay, el agente
  tiene que preguntar.
- **Presupuesto parecido** (P1): solo si el usuario lo pide. La línea que se
  cita la busca el servidor por el concepto; el modelo no da su posición.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Final
from uuid import UUID

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.documents.propose_customers import MIN_NAME_SIMILARITY
from kapataz.application.use_cases.prices.propose_quote_lines import (
    LinePriceProposal,
    LinePriceRequest,
    SimilarQuoteLine,
    find_similar_lines,
    propose_line_prices,
)
from kapataz.domain.assistant.pending_action import JsonValue
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import (
    PriceReferenceKind,
    PriceSource,
    PriceSourceKind,
    QuoteLine,
    QuoteTotals,
    QuoteVersion,
    quote_totals,
)
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.errors import DomainError
from kapataz.domain.money_format import format_euros

# Formato de la carga. Si cambia, sube: una propuesta de otro formato no se
# entiende y no se confirma.
PAYLOAD_FORMAT: Final = 1


class SimilarCustomerExistsError(ApplicationError):
    """Se pide un cliente nuevo y ya hay uno con un nombre parecido (P5)."""

    slug = "cliente-parecido-existente"


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedLine:
    """Una línea como la pide el modelo: sin precio."""

    description: str = field(repr=False)
    quantity: Quantity
    unit: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedQuote:
    """``customer`` es el id de un cliente de la cuenta o el nombre de uno nuevo.

    ``similar_quote`` es el presupuesto que el usuario pidió repetir, si lo dijo.
    """

    customer: CustomerId | str = field(repr=False)
    subject: str | None = field(default=None, repr=False)
    lines: tuple[RequestedLine, ...] = ()
    similar_quote: tuple[PriceReferenceKind, UUID] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposedLine:
    """Una línea propuesta, con lo que hace falta para explicarla y volver a calcularla.

    ``sample_count`` son las muestras del precio habitual, también si no
    llegan al mínimo (RN-07): la tarjeta dice cuántas hay. ``reference_number``
    es el número del presupuesto de la app que cita el precio.
    """

    line: QuoteLine = field(repr=False)
    sample_count: int
    similar_quote: SimilarQuoteLine | None = None
    reference_number: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteProposal:
    """``customer_id`` es None si el cliente es nuevo: se crea al confirmar."""

    title: str = field(repr=False)
    summary: str = field(repr=False)
    customer_id: CustomerId | None
    customer_name: str = field(repr=False)
    subject: str | None = field(repr=False)
    lines: tuple[ProposedLine, ...]

    @property
    def is_new_customer(self) -> bool:
        return self.customer_id is None

    def version(self, *, at: datetime) -> QuoteVersion:
        """El borrador que saldría, para calcular sus importes con el dominio."""
        return _version(tuple(item.line for item in self.lines), self.subject, at)

    def totals(self, *, at: datetime) -> QuoteTotals:
        return quote_totals(self.version(at=at))

    def to_payload(self) -> dict[str, JsonValue]:
        return {
            "format": PAYLOAD_FORMAT,
            "title": self.title,
            "summary": self.summary,
            "customer": {
                "id": None if self.customer_id is None else str(self.customer_id),
                "name": self.customer_name,
            },
            "subject": self.subject,
            "lines": [_line_payload(item) for item in self.lines],
        }


async def has_similar_customer(uow: UnitOfWork, name: str) -> bool:
    """Si la cuenta ya tiene un cliente que se llama igual o parecido (P5)."""
    found = await uow.customers.find_similar_by_name(
        name, min_similarity=MIN_NAME_SIMILARITY, limit=1
    )
    return bool(found)


async def propose_quote(
    uow: UnitOfWork, requested: RequestedQuote, *, today: date, at: datetime
) -> QuoteProposal:
    """La propuesta, con los precios de hoy, en la cuenta fijada en ``uow``."""
    customer_id, name = await _customer(uow, requested.customer)
    cited: Sequence[SimilarQuoteLine | None] = [None] * len(requested.lines)
    if requested.similar_quote is not None:
        kind, reference_id = requested.similar_quote
        cited = await find_similar_lines(
            uow, kind, reference_id, [(line.description, line.unit) for line in requested.lines]
        )
    proposals = await propose_line_prices(
        uow,
        [
            LinePriceRequest(description=line.description, unit=line.unit, similar_quote=similar)
            for line, similar in zip(requested.lines, cited, strict=True)
        ],
        today=today,
    )
    numbers = await _cited_numbers(uow, proposals)
    lines = tuple(
        _proposed_line(position, line, proposal, similar, numbers)
        for position, (line, proposal, similar) in enumerate(
            zip(requested.lines, proposals, cited, strict=True), start=1
        )
    )
    totals = quote_totals(_version(tuple(item.line for item in lines), requested.subject, at))
    return QuoteProposal(
        title=f"Crear presupuesto para {name}",
        summary=_summary(len(lines), totals),
        customer_id=customer_id,
        customer_name=name,
        subject=requested.subject,
        lines=lines,
    )


def read_proposal(payload: Mapping[str, JsonValue]) -> QuoteProposal | None:
    """La propuesta de una carga firmada, o None si no es de este formato.

    La firma ya la ha comprobado quien ejecuta; aquí solo se lee. Una carga que
    no se entiende no se enseña ni se confirma.
    """
    try:
        return _read(payload)
    except (DomainError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        return None


# ---------------------------------------------------------------- armar


def _version(lines: tuple[QuoteLine, ...], subject: str | None, at: datetime) -> QuoteVersion:
    return QuoteVersion(
        id=QuoteVersionId(UUID(int=0)),
        version=1,
        lines=lines,
        recipient_type=None,
        dwelling_over_two_years=None,
        valid_until=None,
        created_at=at,
        subject=subject,
    )


async def _customer(uow: UnitOfWork, customer: CustomerId | str) -> tuple[CustomerId | None, str]:
    if isinstance(customer, str):
        if await has_similar_customer(uow, customer):
            raise SimilarCustomerExistsError("Ya hay un cliente con un nombre parecido.")
        return None, customer
    found = await uow.customers.get(customer)
    if found is None:
        raise CustomerNotFoundError("El cliente no existe.")
    return found.id, found.name


async def _cited_numbers(
    uow: UnitOfWork, proposals: Sequence[LinePriceProposal]
) -> Mapping[QuoteId, DocumentNumber]:
    cited = {
        QuoteId(source.reference_id)
        for proposal in proposals
        if (source := proposal.proposal.source).reference_kind is PriceReferenceKind.QUOTE
        and source.reference_id is not None
    }
    return await uow.quotes.numbers_of(cited) if cited else {}


def _proposed_line(
    position: int,
    requested: RequestedLine,
    proposed: LinePriceProposal,
    similar: SimilarQuoteLine | None,
    numbers: Mapping[QuoteId, DocumentNumber],
) -> ProposedLine:
    proposal = proposed.proposal
    source = proposal.source
    number = None
    if source.reference_kind is PriceReferenceKind.QUOTE and source.reference_id is not None:
        number = numbers.get(QuoteId(source.reference_id))
    return ProposedLine(
        line=QuoteLine(
            id=_line_id(position),
            description=requested.description,
            quantity=requested.quantity,
            unit=requested.unit,
            unit_price=proposal.unit_price,
            price_source=source,
            is_material=proposed.catalog_item is not None and proposed.catalog_item.is_material,
        ),
        sample_count=0 if proposal.usual is None else proposal.usual.sample_count,
        similar_quote=similar,
        reference_number=None if number is None else str(number),
    )


def _line_id(position: int) -> QuoteLineId:
    # Solo distingue las líneas dentro de la propuesta; el borrador tendrá los suyos.
    return QuoteLineId(UUID(int=position))


def _summary(line_count: int, totals: QuoteTotals) -> str:
    lines = "1 línea" if line_count == 1 else f"{line_count} líneas"
    if totals.unpriced_lines == line_count:
        return f"{lines}, sin precio todavía."
    return f"{lines}. Base: {format_euros(totals.base)}, sin IVA."


# ---------------------------------------------------------------- carga


def _line_payload(item: ProposedLine) -> dict[str, JsonValue]:
    line, similar = item.line, item.similar_quote
    return {
        "description": line.description,
        "quantity": str(line.quantity),
        "unit": line.unit,
        "unit_price": _amount(line.unit_price),
        "is_material": line.is_material,
        "source": _source_payload(line.price_source),
        "sample_count": item.sample_count,
        "reference_number": item.reference_number,
        "similar_quote": None
        if similar is None
        else {
            "kind": similar.reference_kind.value,
            "id": str(similar.reference_id),
            "position": similar.position,
        },
    }


def _source_payload(source: PriceSource) -> dict[str, JsonValue]:
    return {
        "kind": source.kind.value,
        "sample_count": source.sample_count,
        "min": _amount(source.minimum),
        "max": _amount(source.maximum),
        "excluded_count": source.excluded_count,
        "reference_id": None if source.reference_id is None else str(source.reference_id),
        "reference_kind": None if source.reference_kind is None else source.reference_kind.value,
    }


def _amount(value: Money | None) -> str | None:
    return None if value is None else str(value.amount)


def _read(payload: Mapping[str, JsonValue]) -> QuoteProposal | None:
    if payload["format"] != PAYLOAD_FORMAT:
        return None
    customer = _mapping(payload["customer"])
    customer_id = _optional_text(customer["id"])
    raw_lines = payload["lines"]
    if not isinstance(raw_lines, list) or not raw_lines:
        return None
    return QuoteProposal(
        title=_text(payload["title"]),
        summary=_text(payload["summary"]),
        customer_id=None if customer_id is None else CustomerId(UUID(customer_id)),
        customer_name=_text(customer["name"]),
        subject=_optional_text(payload["subject"]),
        lines=tuple(
            _read_line(position, _mapping(raw)) for position, raw in enumerate(raw_lines, start=1)
        ),
    )


def _read_line(position: int, raw: Mapping[str, JsonValue]) -> ProposedLine:
    cited = None if raw["similar_quote"] is None else _mapping(raw["similar_quote"])
    return ProposedLine(
        line=QuoteLine(
            id=_line_id(position),
            description=_text(raw["description"]),
            quantity=Quantity.of(_text(raw["quantity"])),
            unit=_optional_text(raw["unit"]),
            unit_price=_optional_money(raw["unit_price"]),
            price_source=_read_source(_mapping(raw["source"])),
            is_material=raw["is_material"] is True,
        ),
        sample_count=_number(raw["sample_count"]),
        similar_quote=None
        if cited is None
        else SimilarQuoteLine(
            reference_kind=PriceReferenceKind(_text(cited["kind"])),
            reference_id=UUID(_text(cited["id"])),
            position=_number(cited["position"]),
        ),
        reference_number=_optional_text(raw["reference_number"]),
    )


def _read_source(raw: Mapping[str, JsonValue]) -> PriceSource:
    reference_id = _optional_text(raw["reference_id"])
    reference_kind = _optional_text(raw["reference_kind"])
    return PriceSource(
        kind=PriceSourceKind(_text(raw["kind"])),
        sample_count=_optional_number(raw["sample_count"]),
        minimum=_optional_money(raw["min"]),
        maximum=_optional_money(raw["max"]),
        excluded_count=_optional_number(raw["excluded_count"]),
        reference_id=None if reference_id is None else UUID(reference_id),
        reference_kind=None if reference_kind is None else PriceReferenceKind(reference_kind),
    )


def _mapping(value: JsonValue) -> Mapping[str, JsonValue]:
    if not isinstance(value, dict):
        raise TypeError("Se esperaba un objeto.")
    return value


def _text(value: JsonValue) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError("Se esperaba un texto.")
    return value


def _optional_text(value: JsonValue) -> str | None:
    return None if value is None else _text(value)


def _number(value: JsonValue) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("Se esperaba un número.")
    return value


def _optional_number(value: JsonValue) -> int | None:
    return None if value is None else _number(value)


def _optional_money(value: JsonValue) -> Money | None:
    return None if value is None else Money.of(_text(value))
