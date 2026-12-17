"""El cobro que propone el agente: lo que enseña la tarjeta y lo que se firma (ADR-018, D5).

Al confirmarlo queda apuntado, con las mismas reglas que la hoja «Apuntar
cobro» (``register_movement_in``, RN-F-10); se puede anular desde la ficha.
Devolver y anular no tienen herramienta.

- **Importe**: el que ha dicho el usuario (lo comprueba el preparador) o, sin
  él, lo que toca cobrar ahora, como precarga la hoja (``docs/08`` §10.1):
  lo pendiente, sin las garantías que no han vencido.
- **Forma de pago**: la dice el usuario; la hoja no marca ninguna de antemano.
- La tarjeta enseña lo que quedará pendiente y el aviso del efectivo o de
  Bizum en una obra al 10 % (RN-F-13).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Final
from uuid import UUID

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.invoices.common import settlement_of
from kapataz.application.use_cases.invoices.movements import MovementInput
from kapataz.domain.assistant.pending_action import JsonValue
from kapataz.domain.billing.balance import check_payment, substitutions
from kapataz.domain.billing.errors import (
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
    PaymentExceedsPendingError,
)
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.payment import (
    PaymentKind,
    PaymentMethod,
    check_paid_at,
    warns_payment_on_reduced_works,
)
from kapataz.domain.errors import DomainError
from kapataz.domain.money_format import format_euros

PAYLOAD_FORMAT: Final = 1


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedPayment:
    """``amount`` None: lo que toca cobrar ahora, calculado por el servidor."""

    invoice_id: InvoiceId
    amount: Money | None
    paid_at: date
    method: PaymentMethod


@dataclass(frozen=True, slots=True, kw_only=True)
class PaymentProposal:
    payload: Mapping[str, JsonValue] = field(repr=False)


async def propose_payment(
    uow: UnitOfWork, requested: RequestedPayment, *, today: date
) -> PaymentProposal:
    """La propuesta en la cuenta fijada en ``uow``, sin escribir nada.

    Los errores de la hoja: ``InvoiceNotIssuedError``, ``InvoiceSubstitutedError``,
    ``PaymentExceedsPendingError`` o ``InvalidPaymentError`` (fecha futura).
    """
    invoice = await uow.invoices.get(requested.invoice_id)
    if invoice is None or not invoice.is_issued:
        raise InvoiceNotIssuedError("Un borrador no tiene cobros.")
    settlement = await settlement_of(uow, invoice, today=today)
    substitute = substitutions(settlement.group).get(invoice.id)
    if substitute is not None:
        raise InvoiceSubstitutedError(substitute)
    check_paid_at(requested.paid_at, today)
    balance = settlement.balance
    amount = requested.amount
    if amount is None:
        amount = balance.due_now
        if not amount.is_positive():
            raise PaymentExceedsPendingError(balance.pending)
    check_payment(balance, amount)
    customer = await uow.customers.get(invoice.customer_id)
    number = str(invoice.number)
    pending_after = balance.pending - amount
    return PaymentProposal(
        payload={
            "format": PAYLOAD_FORMAT,
            "title": f"Apuntar un cobro de {format_euros(amount)}",
            "summary": f"De la factura {number}.",
            "invoice": {"id": str(invoice.id), "number": number},
            "customer": {"name": None if customer is None else customer.name},
            "amount": str(amount.amount),
            "paid_at": requested.paid_at.isoformat(),
            "method": requested.method.value,
            "pending_after": str(pending_after.amount),
            "method_warning": warns_payment_on_reduced_works(invoice.treatment, requested.method),
        }
    )


def read_payment(payload: Mapping[str, JsonValue]) -> tuple[InvoiceId, MovementInput] | None:
    """El cobro firmado, o None si la carga no es de este formato."""
    try:
        if payload["format"] != PAYLOAD_FORMAT:
            return None
        invoice = payload["invoice"]
        if not isinstance(invoice, dict):
            return None
        return InvoiceId(UUID(str(invoice["id"]))), MovementInput(
            kind=PaymentKind.PAYMENT,
            amount=Money.of(str(payload["amount"])),
            paid_at=date.fromisoformat(str(payload["paid_at"])),
            method=PaymentMethod(str(payload["method"])),
        )
    except (DomainError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        return None
