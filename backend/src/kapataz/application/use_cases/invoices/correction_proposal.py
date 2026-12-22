"""La rectificativa que propone el agente: lo que enseña la tarjeta y lo que se firma (ADR-018).

Como en la pantalla «Corregir la factura» (``docs/08`` §10.2), el usuario dice
qué ha pasado y cómo tenía que ser; la clase, el tipo y los importes los pone
el dominio (``prepare_correction``). Motivos (Borja, 17/12/2026, fase 2.8b):

- **no correspondía** (``not_due``) y **datos** (``wrong_data``), sin más
  datos: la de datos sustituye la factura con los que el cliente tiene hoy;
- **cantidad o precio** (``wrong_amount``) y **trabajo cambiado**
  (``work_changed``): cada línea se nombra por su concepto y el servidor la
  busca en la factura (``find_concept``). Lo que no se dice de una línea se
  queda como estaba. En un anticipo, lo cobrado de verdad. Un precio o un
  importe nuevo tiene que haberlo escrito el usuario (lo comprueba el
  preparador);
- **el IVA** no: el agente remite a la pantalla.

La carga firmada lleva lo que pinta la tarjeta (motivo, cambios línea a línea
o, en un anticipo, lo facturado y lo cobrado de verdad, el borrador con sus
importes y el saldo que quedaría al emitirla) y lo que hace falta para volver
a prepararla al confirmar (``request``).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Final
from uuid import UUID, uuid4

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.invoices.corrections import preview_correction
from kapataz.application.use_cases.invoices.invoice_proposal import (
    QuoteLineNotMatchedError,
    drafts_payload,
)
from kapataz.domain.assistant.pending_action import JsonValue
from kapataz.domain.billing.balance import InvoiceBalance, balance_once_issued
from kapataz.domain.billing.codes import LineOrigin
from kapataz.domain.billing.correction import (
    CorrectionCause,
    CorrectionRequest,
    CorrectLine,
)
from kapataz.domain.billing.errors import InvoiceNotIssuedError
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.catalog.concepts import find_concept
from kapataz.domain.errors import DomainError

# El 2 añade la descripción del borrador (S8-01) y lo cobrado de un anticipo (S8-02).
PAYLOAD_FORMAT: Final = 2

# Los que propone el agente; el IVA, desde la pantalla.
AGENT_CAUSES: Final = frozenset(
    {
        CorrectionCause.NOT_DUE,
        CorrectionCause.WRONG_DATA,
        CorrectionCause.WRONG_AMOUNT,
        CorrectionCause.WORK_CHANGED,
    }
)
_AMOUNT_CAUSES: Final = frozenset({CorrectionCause.WRONG_AMOUNT, CorrectionCause.WORK_CHANGED})


class CorrectionDataError(ApplicationError):
    """Los datos no son los de ese motivo: faltan las líneas o lo cobrado, o sobran."""

    slug = "datos-de-la-correccion-no-validos"


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedLineChange:
    """Cómo tenía que ser una línea; lo que no se dice, como estaba.

    ``not_done``: ese trabajo no se hizo (la pantalla lo dice sin cantidad).
    """

    description: str = field(repr=False)
    quantity: Quantity | None = None
    unit_price: Money | None = None
    not_done: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedCorrection:
    invoice_id: InvoiceId
    cause: CorrectionCause
    lines: tuple[RequestedLineChange, ...] = ()
    gross_amount: Money | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CorrectionProposal:
    payload: Mapping[str, JsonValue] = field(repr=False)


async def propose_correction(
    uow: UnitOfWork, requested: RequestedCorrection, *, today: date, now: datetime
) -> CorrectionProposal:
    """La propuesta en la cuenta fijada en ``uow``, sin escribir nada.

    Los errores de la pantalla (``CorrectionNotAvailableError``,
    ``InvoiceNotFoundError``…), ``CorrectionDataError`` o
    ``QuoteLineNotMatchedError``.
    """
    if requested.cause not in AGENT_CAUSES:
        raise CorrectionDataError("Ese motivo se corrige desde la pantalla.")
    invoice = await uow.invoices.get(requested.invoice_id)
    if invoice is None or not invoice.is_issued:
        raise InvoiceNotIssuedError("Solo se corrige una factura emitida.")
    request, changes = correction_request(invoice, requested)
    target, draft = await preview_correction(
        uow, requested.invoice_id, request, new_id=uuid4, now=now
    )
    group = await uow.invoices.list_group([item.invoice_id for item in draft.rectified])
    movements = await uow.payments.list_for([item.id for item in group])
    balance = balance_once_issued(draft, group, movements, today)
    customer = await uow.customers.get(invoice.customer_id)
    number = str(target.invoice.number)
    return CorrectionProposal(
        payload={
            "format": PAYLOAD_FORMAT,
            "title": f"Corregir la factura {number}",
            "summary": draft.reason or "",
            "invoice": {"id": str(target.invoice.id), "number": number},
            "customer": {"name": None if customer is None else customer.name},
            "cause": requested.cause.value,
            "reason": draft.reason,
            "correction_type": draft.correction_type.value,
            "request": request_payload(requested.invoice_id, request),
            "changes": changes,
            "advance": None
            if requested.gross_amount is None
            else {
                "invoiced": str((target.net_base + target.net_tax).amount),
                "collected": str(requested.gross_amount.amount),
            },
            "draft": drafts_payload((draft,))[0],
            "balance_after": _balance_payload(balance),
        }
    )


def correction_request(
    invoice: Invoice, requested: RequestedCorrection
) -> tuple[CorrectionRequest, list[JsonValue]]:
    """La corrección como la pide la pantalla, y los cambios línea a línea para la tarjeta."""
    cause = requested.cause
    amounts = cause in _AMOUNT_CAUSES
    is_advance = invoice.gross_amount is not None
    wants_gross = amounts and is_advance
    if (requested.gross_amount is not None) != wants_gross or (
        bool(requested.lines) != (amounts and not is_advance)
    ):
        raise CorrectionDataError("Los datos no son los de ese motivo.")
    if wants_gross:
        return CorrectionRequest(cause=cause, gross_amount=requested.gross_amount), []
    eligible = [
        (position, line)
        for position, line in enumerate(invoice.lines, start=1)
        if line.origin is not LineOrigin.PRIOR_INVOICE
    ]
    descriptions = [line.description for _, line in eligible]
    corrected: list[CorrectLine] = []
    changes: list[JsonValue] = []
    for change in requested.lines:
        found = find_concept(descriptions, change.description)
        if found is None:
            raise QuoteLineNotMatchedError("Esa línea no está en la factura.")
        position, line = eligible[found]
        if any(item.position == position for item in corrected):
            raise QuoteLineNotMatchedError("Esa línea se nombra dos veces.")
        quantity = line.quantity if change.quantity is None else change.quantity
        price = line.unit_price if change.unit_price is None else change.unit_price
        done = not change.not_done
        corrected.append(
            CorrectLine(
                position=position,
                quantity=quantity if done else None,
                unit_price=price,
                discount=line.discount,
            )
        )
        changes.append(
            {
                "description": line.description,
                "quantity_before": str(line.quantity),
                "unit_price_before": str(line.unit_price.amount),
                "quantity_after": str(quantity) if done else None,
                "unit_price_after": str(price.amount),
            }
        )
    return CorrectionRequest(cause=cause, lines=tuple(corrected)), changes


def request_payload(invoice_id: InvoiceId, request: CorrectionRequest) -> dict[str, JsonValue]:
    return {
        "invoice_id": str(invoice_id),
        "cause": request.cause.value,
        "gross_amount": None if request.gross_amount is None else str(request.gross_amount.amount),
        "lines": [
            {
                "position": line.position,
                "quantity": None if line.quantity is None else str(line.quantity),
                "unit_price": str(line.unit_price.amount),
                "discount": None if line.discount is None else str(line.discount.value),
            }
            for line in request.lines
        ],
    }


def read_request(payload: Mapping[str, JsonValue]) -> tuple[InvoiceId, CorrectionRequest] | None:
    """La corrección firmada, o None si la carga no es de este formato."""
    try:
        if payload["format"] != PAYLOAD_FORMAT:
            return None
        raw = payload["request"]
        if not isinstance(raw, dict):
            return None
        lines = raw["lines"]
        gross = raw["gross_amount"]
        if not isinstance(lines, list) or not (gross is None or isinstance(gross, str)):
            return None
        request = CorrectionRequest(
            cause=CorrectionCause(str(raw["cause"])),
            gross_amount=None if gross is None else Money.of(gross),
            lines=tuple(
                CorrectLine(
                    position=int(str(line["position"])),
                    quantity=None
                    if line["quantity"] is None
                    else Quantity.of(str(line["quantity"])),
                    unit_price=Money.of(str(line["unit_price"])),
                    discount=None
                    if line["discount"] is None
                    else Percentage.of(str(line["discount"])),
                )
                for line in lines
                if isinstance(line, dict)
            ),
        )
        return InvoiceId(UUID(str(raw["invoice_id"]))), request
    except (DomainError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        return None


def _balance_payload(balance: InvoiceBalance) -> JsonValue:
    pending = balance.pending
    return {
        "status": balance.status.value,
        "pending": str((pending if pending.is_positive() else Money.zero()).amount),
        "refundable": str(balance.refundable.amount),
    }
