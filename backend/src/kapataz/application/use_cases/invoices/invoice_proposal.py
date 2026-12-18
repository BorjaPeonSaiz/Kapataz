"""La factura que propone el agente: lo que enseña la tarjeta y lo que se firma (D5, ADR-018).

``propose_invoice`` convierte lo que pide el modelo en un ``InvoiceProposal``
sin escribir nada. Hay dos clases (Borja, 17/12/2026, fase 2.8b):

- **Suelta**: un cliente de la cuenta y las líneas con su cantidad, **sin
  precios**. Los pone la misma regla que el presupuesto (``propose_line_prices``,
  ADR-023). Una línea sin precio no se propone: una factura no tiene líneas sin
  precio, y el modelo no puede inventarlo.
- **De un presupuesto**: la fase (completa, anticipo, certificación o final).
  Los borradores salen de ``phase_drafts``, lo mismo que en la pantalla
  «Facturar». El anticipo lleva lo cobrado, que tiene que haber dicho el
  usuario (lo comprueba el preparador). En la certificación, cada línea se
  nombra por su concepto y el servidor la busca en el presupuesto
  (``find_concept``); con duda, no se adivina.

Los trabajos adicionales y la garantía no se proponen: se añaden después en
el editor del borrador.

**La carga firmada** lleva lo que pinta la tarjeta (borradores con su
descripción, sus líneas e importes, ya calculados por el dominio, y los
avisos) y lo que hace falta para volver a prepararla al confirmar
(``request_payload``). El ejecutor compara lo que sale entonces con lo firmado
(``drafts_payload``): si difiere, la propuesta ya no está al día. Todo lo que
acaba en el borrador sale en la tarjeta (S7-02, S8-01): la descripción es el
asunto del PDF y la ``DescripcionOperacion`` del registro de alta. Los
importes van como texto, nunca en ``float``.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Final
from uuid import UUID, uuid4

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.invoices.create_invoice_drafts import (
    PhaseRequest,
    phase_drafts,
)
from kapataz.application.use_cases.prices.propose_quote_lines import (
    LinePriceRequest,
    propose_line_prices,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.pending_action import JsonValue
from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.errors import QuoteNotFoundError
from kapataz.domain.billing.ids import InvoiceId, QuoteId, QuoteLineId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import PriceSourceKind, Quote
from kapataz.domain.billing.quote_billing import pending_excess
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.catalog.concepts import find_concept
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.errors import DomainError
from kapataz.domain.money_format import format_euros

# Formato de la carga. Si cambia, sube: una propuesta de otro formato no se
# entiende y no se confirma. El 2 añade la descripción de cada borrador (S8-01).
PAYLOAD_FORMAT: Final = 2

_GENERAL = VatTreatment.taxed(TaxRate.general())

PHASE_TITLES: Final[Mapping[BillingPhase, str]] = {
    BillingPhase.FULL: "la factura",
    BillingPhase.ADVANCE: "la factura de anticipo",
    BillingPhase.PROGRESS: "la certificación",
    BillingPhase.FINAL: "la factura final",
}


class UnpricedLineError(ApplicationError):
    """Una línea de una factura suelta no tiene precio en el catálogo ni en lo facturado."""

    slug = "linea-sin-precio"


class QuoteLineNotMatchedError(ApplicationError):
    """Un concepto de la certificación no es, sin duda, ninguna línea del presupuesto."""

    slug = "linea-del-presupuesto-no-encontrada"


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedInvoiceLine:
    """Una línea como la pide el modelo: concepto y cantidad, sin precio."""

    description: str = field(repr=False)
    quantity: Quantity
    unit: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedInvoice:
    """Lo que pide el modelo, ya con las referencias resueltas.

    Suelta: ``customer_id`` y ``lines``. De un presupuesto: ``quote_id`` y
    ``phase``; ``gross_amount`` en el anticipo y ``lines`` (lo hecho ahora) en
    la certificación.
    """

    customer_id: CustomerId | None = None
    description: str | None = field(default=None, repr=False)
    quote_id: QuoteId | None = None
    phase: BillingPhase | None = None
    gross_amount: Money | None = None
    lines: tuple[RequestedInvoiceLine, ...] = ()

    def __post_init__(self) -> None:
        if (self.customer_id is None) == (self.quote_id is None):
            msg = "Una factura es suelta o de un presupuesto."
            raise ValueError(msg)
        if (self.quote_id is None) != (self.phase is None):
            msg = "La fase es de una factura de un presupuesto."
            raise ValueError(msg)
        if (self.phase is BillingPhase.ADVANCE) != (self.gross_amount is not None):
            msg = "El importe cobrado es del anticipo, y solo de él."
            raise ValueError(msg)
        needs_lines = self.quote_id is None or self.phase is BillingPhase.PROGRESS
        if needs_lines != bool(self.lines):
            msg = "Las líneas son de una factura suelta o de una certificación."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceProposal:
    """La propuesta, tal como se firma y se enseña.

    ``request`` es lo que hace falta para volver a prepararla; ``drafts``, los
    borradores que saldrían, ya en forma de carga.
    """

    title: str = field(repr=False)
    summary: str = field(repr=False)
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    quote_id: QuoteId | None
    quote_number: str | None
    phase: BillingPhase | None
    request: Mapping[str, JsonValue] = field(repr=False)
    drafts: list[JsonValue] = field(repr=False)
    warnings: list[JsonValue] = field(repr=False)

    def to_payload(self) -> dict[str, JsonValue]:
        return {
            "format": PAYLOAD_FORMAT,
            "title": self.title,
            "summary": self.summary,
            "customer": {"id": str(self.customer_id), "name": self.customer_name, "is_new": False},
            "quote": None
            if self.quote_id is None
            else {"id": str(self.quote_id), "number": self.quote_number},
            "phase": None if self.phase is None else self.phase.value,
            "request": dict(self.request),
            "drafts": self.drafts,
            "warnings": self.warnings,
        }


async def propose_invoice(
    uow: UnitOfWork, requested: RequestedInvoice, *, today: date, now: datetime
) -> InvoiceProposal:
    """La propuesta en la cuenta fijada en ``uow``, sin escribir nada.

    ``CustomerNotFoundError``, ``QuoteNotFoundError``,
    ``PhaseNotAvailableError``, ``UnpricedLineError`` o
    ``QuoteLineNotMatchedError`` si no se puede preparar.
    """
    if requested.quote_id is None:
        return await _standalone(uow, requested, today=today, now=now)
    return await _from_quote(uow, requested, now=now)


async def standalone_lines(
    uow: UnitOfWork, lines: Sequence[RequestedInvoiceLine], *, today: date
) -> tuple[tuple[LineItem, PriceSourceKind], ...]:
    """Las líneas de una factura suelta con el precio de la regla de ADR-023 y su origen."""
    proposals = await propose_line_prices(
        uow,
        [LinePriceRequest(description=line.description, unit=line.unit) for line in lines],
        today=today,
    )
    priced: list[tuple[LineItem, PriceSourceKind]] = []
    for line, proposed in zip(lines, proposals, strict=True):
        price = proposed.proposal.unit_price
        if price is None:
            raise UnpricedLineError("Una línea no tiene precio.")
        item = proposed.catalog_item
        priced.append(
            (
                LineItem(
                    description=line.description,
                    quantity=line.quantity,
                    unit_price=price,
                    is_material=item is not None and item.is_material,
                    unit=line.unit,
                ),
                proposed.proposal.source.kind,
            )
        )
    return tuple(priced)


def standalone_draft(
    *,
    tenant_id: TenantId,
    customer_id: CustomerId,
    description: str | None,
    lines: tuple[LineItem, ...],
    new_id: InvoiceId,
    now: datetime,
) -> Invoice:
    """El borrador de una factura suelta, con el IVA general hasta que se rellena el editor."""
    return Invoice(
        id=new_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        # La definitiva es la de «Mis datos» al emitir.
        series=Series.invoices(),
        treatment=_GENERAL,
        lines=lines,
        created_at=now,
        description=description,
    )


def request_of(payload: Mapping[str, JsonValue]) -> RequestedInvoice | None:
    """Lo pedido, leído de una carga firmada, o None si no es de este formato."""
    try:
        if payload["format"] != PAYLOAD_FORMAT:
            return None
        raw = _mapping(payload["request"])
        quote_id = _optional_text(raw["quote_id"])
        customer_id = _optional_text(raw["customer_id"])
        phase = _optional_text(raw["phase"])
        gross = _optional_text(raw["gross_amount"])
        return RequestedInvoice(
            customer_id=None if customer_id is None else CustomerId(UUID(customer_id)),
            description=_optional_text(raw["description"]),
            quote_id=None if quote_id is None else QuoteId(UUID(quote_id)),
            phase=None if phase is None else BillingPhase(phase),
            gross_amount=None if gross is None else Money.of(gross),
            lines=tuple(
                RequestedInvoiceLine(
                    description=_text(line["description"]),
                    quantity=Quantity.of(_text(line["quantity"])),
                    unit=_optional_text(line["unit"]),
                )
                for line in map(_mapping, _list(raw["lines"]))
            ),
        )
    except (DomainError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        return None


def drafts_payload(
    drafts: Sequence[Invoice],
    *,
    sources: Sequence[PriceSourceKind | None] = (),
) -> list[JsonValue]:
    """Los borradores como los enseña la tarjeta: líneas e importes del dominio."""
    return [
        _draft_payload(draft, sources if index == 0 else ()) for index, draft in enumerate(drafts)
    ]


def warnings_payload(
    drafts: Sequence[Invoice], quote: Quote | None, invoices: Collection[Invoice]
) -> list[JsonValue]:
    """Los avisos de la propuesta: hoy, si supera lo que queda por facturar (RN-F-11).

    Cada borrador cuenta con los demás de la propuesta, como en la pantalla.
    """
    if quote is None:
        return []
    version = quote.current_version
    together = (*invoices, *drafts)
    warnings: list[JsonValue] = []
    for draft in drafts:
        excess = pending_excess(draft, version, together)
        if excess is not None:
            warnings.append(
                {
                    "code": "exceeds_pending",
                    "pending": str(excess.pending.amount),
                    "excess": str(excess.excess.amount),
                }
            )
    return warnings


# ---------------------------------------------------------------- preparar


async def _standalone(
    uow: UnitOfWork, requested: RequestedInvoice, *, today: date, now: datetime
) -> InvoiceProposal:
    if requested.customer_id is None:  # pragma: no cover - lo impide RequestedInvoice
        raise ValueError("Falta el cliente.")
    customer = await uow.customers.get(requested.customer_id)
    if customer is None:
        raise CustomerNotFoundError("El cliente no existe.")
    priced = await standalone_lines(uow, requested.lines, today=today)
    draft = standalone_draft(
        tenant_id=customer.tenant_id,
        customer_id=customer.id,
        description=requested.description,
        lines=tuple(line for line, _ in priced),
        new_id=InvoiceId(uuid4()),
        now=now,
    )
    return InvoiceProposal(
        title=f"Preparar una factura para {customer.name}",
        summary=_summary((draft,)),
        customer_id=customer.id,
        customer_name=customer.name,
        quote_id=None,
        quote_number=None,
        phase=None,
        request=_request_payload(requested),
        drafts=drafts_payload((draft,), sources=[source for _, source in priced]),
        warnings=[],
    )


async def _from_quote(
    uow: UnitOfWork, requested: RequestedInvoice, *, now: datetime
) -> InvoiceProposal:
    quote_id, phase = requested.quote_id, requested.phase
    if quote_id is None or phase is None:  # pragma: no cover - lo impide RequestedInvoice
        raise ValueError("Falta el presupuesto.")
    quote = await uow.quotes.get(quote_id)
    if quote is None:
        raise QuoteNotFoundError("El presupuesto no existe.")
    customer = await uow.customers.get(quote.customer_id)
    if customer is None:  # pragma: no cover - lo impide la clave foránea
        raise CustomerNotFoundError("El cliente no existe.")
    invoices = await uow.invoices.list_for_quote(quote_id)
    request = phase_request(quote, requested)
    drafts = phase_drafts(quote, invoices, request, new_id=uuid4, now=now)
    number = await uow.quotes.numbers_of({quote_id})
    return InvoiceProposal(
        title=f"Preparar {PHASE_TITLES[phase]} para {customer.name}",
        summary=_summary(drafts),
        customer_id=customer.id,
        customer_name=customer.name,
        quote_id=quote_id,
        quote_number=None if quote_id not in number else str(number[quote_id]),
        phase=phase,
        request=_request_payload(requested),
        drafts=drafts_payload(drafts),
        warnings=warnings_payload(drafts, quote, invoices),
    )


def phase_request(quote: Quote, requested: RequestedInvoice) -> PhaseRequest:
    """La fase como la pide la pantalla «Facturar»; los conceptos, ya buscados en el presupuesto."""
    phase = requested.phase
    if phase is None:  # pragma: no cover - lo impide RequestedInvoice
        raise ValueError("Falta la fase.")
    done: dict[QuoteLineId, Quantity] = {}
    if phase is BillingPhase.PROGRESS:
        lines = quote.current_version.lines
        descriptions = [line.description for line in lines]
        for line in requested.lines:
            position = find_concept(descriptions, line.description)
            if position is None or lines[position].id in done:
                raise QuoteLineNotMatchedError("Esa línea no está en el presupuesto.")
            done[lines[position].id] = line.quantity
    return PhaseRequest(phase=phase, gross_amount=requested.gross_amount, done=done)


def _summary(drafts: Sequence[Invoice]) -> str:
    total = drafts[0].totals.total_amount
    for draft in drafts[1:]:
        total += draft.totals.total_amount
    count = "1 borrador" if len(drafts) == 1 else f"{len(drafts)} borradores"
    return f"{count}. Total: {format_euros(total)}, IVA incluido."


# ---------------------------------------------------------------- carga


def _request_payload(requested: RequestedInvoice) -> dict[str, JsonValue]:
    return {
        "customer_id": None if requested.customer_id is None else str(requested.customer_id),
        "description": requested.description,
        "quote_id": None if requested.quote_id is None else str(requested.quote_id),
        "phase": None if requested.phase is None else requested.phase.value,
        "gross_amount": None
        if requested.gross_amount is None
        else str(requested.gross_amount.amount),
        "lines": [
            {"description": line.description, "quantity": str(line.quantity), "unit": line.unit}
            for line in requested.lines
        ],
    }


def _draft_payload(draft: Invoice, sources: Sequence[PriceSourceKind | None]) -> JsonValue:
    totals = draft.totals
    return {
        "phase": None if draft.phase_type is None else draft.phase_type.value,
        "description": draft.description,
        "lines": [
            _line_payload(line, sources[n] if n < len(sources) else None)
            for n, line in enumerate(draft.lines)
        ],
        "base": str(totals.base.amount),
        "tax": str(totals.tax.amount),
        "total": str(totals.total_amount.amount),
    }


def _line_payload(line: LineItem, source: PriceSourceKind | None) -> JsonValue:
    return {
        "description": line.description,
        "quantity": str(line.quantity),
        "unit": line.unit,
        "unit_price": str(line.unit_price.amount),
        "discount": None if line.discount is None else str(line.discount.value),
        "amount": str(line.base.amount),
        "price_source": None if source is None else source.value,
    }


def _mapping(value: JsonValue) -> Mapping[str, JsonValue]:
    if not isinstance(value, dict):
        raise TypeError("Se esperaba un objeto.")
    return value


def _list(value: JsonValue) -> list[JsonValue]:
    if not isinstance(value, list):
        raise TypeError("Se esperaba una lista.")
    return value


def _text(value: JsonValue) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError("Se esperaba un texto.")
    return value


def _optional_text(value: JsonValue) -> str | None:
    return None if value is None else _text(value)
