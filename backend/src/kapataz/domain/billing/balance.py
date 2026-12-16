"""Saldo de una factura junto con sus rectificativas (``InvoiceBalance``, RN-F-10, ADR-037).

Una factura y las que la rectifican comparten un solo saldo: lo que queda por
cobrar o, si se cobró de más, lo que hay que devolver. Los cobros no se mueven
nunca, tampoco al sustituir una factura.

- **Cobrable:** la suma de lo cobrable de cada factura del grupo. Una sustituida
  no cuenta; una rectificativa por diferencias suma con su signo.
- **Cobrado:** los cobros menos las devoluciones, sin los anulados.
- **Vencido:** cada factura aporta tramos con su fecha (lo que se cobra ahora y
  la garantía). Lo cobrado y las rectificativas a la baja se aplican primero a
  lo que vence antes, así que la app nunca reclama de más (RF-FA-14).

El listado calcula lo mismo en SQL (``SqlReceivables``); una prueba de
integración compara los dos caminos sobre los mismos datos.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.errors import (
    InvoiceNotIssuedError,
    PaymentAlreadyVoidedError,
    PaymentExceedsPendingError,
    RefundExceedsOverpaidError,
    VoidNotAllowedError,
)
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.payment import Payment


class PaymentStatus(StrEnum):
    """Estado de cobro de un grupo de facturas."""

    PENDING = "pending"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    # Sin nada que cobrar ni cobrado: por ejemplo, una factura rectificada entera.
    NOTHING_DUE = "nothing_due"
    REFUND_DUE = "refund_due"


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceBalance:
    """Lo cobrable y lo cobrado de una factura con las que comparten su saldo.

    ``overdue`` es lo vencido hoy y nunca pasa de lo pendiente. ``next_due`` es
    la fecha del tramo más antiguo que falta por cobrar: ya pasada si hay algo
    vencido; None si no hay fecha o no queda nada.
    """

    collectible: Money
    paid: Money
    overdue: Money
    next_due: date | None
    # De lo pendiente, lo que se cobra ahora: sin las garantías que no han vencido.
    due_now: Money

    @property
    def pending(self) -> Money:
        """Lo que queda por cobrar; negativo si hay que devolver."""
        return self.collectible - self.paid

    @property
    def refundable(self) -> Money:
        """Lo cobrado de más, en positivo."""
        pending = self.pending
        return -pending if pending.is_negative() else Money.zero()

    @property
    def status(self) -> PaymentStatus:
        pending = self.pending
        if pending.is_negative():
            return PaymentStatus.REFUND_DUE
        if pending.is_zero():
            return PaymentStatus.NOTHING_DUE if self.paid.is_zero() else PaymentStatus.PAID
        return PaymentStatus.PENDING if self.paid.is_zero() else PaymentStatus.PARTIALLY_PAID

    @property
    def is_overdue(self) -> bool:
        return self.overdue.is_positive()

    def days_overdue(self, today: date) -> int | None:
        """Días desde que venció lo más antiguo sin cobrar, o None si nada ha vencido.

        Vence el día siguiente al del vencimiento: el mismo día aún está en plazo.
        """
        if not self.is_overdue or self.next_due is None:
            return None
        return (today - self.next_due).days


@dataclass(frozen=True, slots=True)
class _Tranche:
    amount: Money
    due_date: date | None
    is_guarantee: bool = False

    def has_matured(self, today: date) -> bool:
        return self.due_date is not None and self.due_date < today


def substitutions(invoices: Iterable[Invoice]) -> dict[InvoiceId, InvoiceId]:
    """Qué rectificativa emitida sustituye a cada factura sustituida."""
    return {
        item.invoice_id: invoice.id
        for invoice in invoices
        if isinstance(invoice, CorrectiveInvoice)
        and invoice.is_issued
        and invoice.correction_type is CorrectionType.SUBSTITUTION
        for item in invoice.rectified
    }


def standing_invoices(group: Collection[Invoice]) -> tuple[Invoice, ...]:
    """Las del grupo que cuentan, de la más antigua a la última: sin las sustituidas.

    La primera es la que lleva el saldo en el listado (``docs/08`` §7).
    """
    substituted = substitutions(group)
    return tuple(
        sorted(
            (invoice for invoice in group if invoice.id not in substituted),
            key=lambda invoice: (invoice.issued_at is None, invoice.issued_at, invoice.id),
        )
    )


def invoice_balance(
    group: Collection[Invoice], movements: Iterable[Payment], today: date
) -> InvoiceBalance:
    """El saldo de ``group``: una factura emitida y todas las que comparten su saldo.

    ``today`` es la fecha en España, del ``Clock`` de quien llama.
    """
    if any(not invoice.is_issued for invoice in group):
        raise InvoiceNotIssuedError("Solo las facturas emitidas tienen saldo.")
    return _balance(standing_invoices(group), movements, today)


def balance_once_issued(
    draft: CorrectiveInvoice, group: Collection[Invoice], movements: Iterable[Payment], today: date
) -> InvoiceBalance:
    """El saldo que quedaría al emitir la rectificativa, para la hoja de confirmación."""
    replaced: set[InvoiceId] = set()
    if draft.correction_type is CorrectionType.SUBSTITUTION:
        replaced = {item.invoice_id for item in draft.rectified}
    standing = [invoice for invoice in standing_invoices(group) if invoice.id not in replaced]
    return _balance([*standing, draft], movements, today)


def _balance(
    standing: Collection[Invoice], movements: Iterable[Payment], today: date
) -> InvoiceBalance:
    collectible = sum_money(invoice.totals.collectible for invoice in standing)
    paid = sum_money(
        -movement.amount if movement.is_refund else movement.amount
        for movement in movements
        if not movement.is_voided
    )
    pending = collectible - paid
    tranches = sorted(
        (tranche for invoice in standing for tranche in _tranches(invoice)),
        key=lambda tranche: (
            tranche.due_date is None,
            tranche.due_date or today,
            tranche.is_guarantee,
        ),
    )
    unpaid = _unpaid(tranches, pending)
    return InvoiceBalance(
        collectible=collectible,
        paid=paid,
        overdue=sum_money(amount for tranche, amount in unpaid if tranche.has_matured(today)),
        next_due=unpaid[0][0].due_date if unpaid else None,
        due_now=sum_money(
            amount
            for tranche, amount in unpaid
            if not tranche.is_guarantee or tranche.has_matured(today)
        ),
    )


def _tranches(invoice: Invoice) -> list[_Tranche]:
    """Lo que esa factura añade a lo que hay que cobrar, con su vencimiento.

    Lo que resta (una rectificativa a la baja) no es un tramo: rebaja lo
    pendiente del grupo, empezando por lo que vence antes.
    """
    totals = invoice.totals
    tranches = [_Tranche(totals.amount_due, invoice.due_date)]
    if invoice.guarantee is not None:
        tranches.append(_Tranche(totals.guarantee, invoice.guarantee.due_date, is_guarantee=True))
    return [tranche for tranche in tranches if tranche.amount.is_positive()]


def _unpaid(tranches: list[_Tranche], pending: Money) -> list[tuple[_Tranche, Money]]:
    """Lo que falta de cada tramo. Lo ya cubierto va primero a lo que vence antes.

    Por eso se reparte desde el último: lo pendiente está en lo que vence más tarde.
    """
    unpaid: list[tuple[_Tranche, Money]] = []
    remaining = pending
    for tranche in reversed(tranches):
        if not remaining.is_positive():
            break
        amount = min(tranche.amount, remaining)
        unpaid.append((tranche, amount))
        remaining -= amount
    return unpaid[::-1]


def check_payment(balance: InvoiceBalance, amount: Money) -> None:
    """RN-F-10: rechaza un cobro mayor que lo pendiente, diciendo cuánto queda."""
    pending = balance.pending if balance.pending.is_positive() else Money.zero()
    if amount > pending:
        raise PaymentExceedsPendingError(pending)


def check_refund(balance: InvoiceBalance, amount: Money) -> None:
    """ADR-037: rechaza una devolución mayor que lo cobrado de más, diciendo cuánto es."""
    if amount > balance.refundable:
        raise RefundExceedsOverpaidError(balance.refundable)


def check_void(movement: Payment, balance: InvoiceBalance) -> None:
    """Un movimiento se anula una vez, y lo devuelto nunca pasa de lo cobrado."""
    if movement.is_voided:
        raise PaymentAlreadyVoidedError("Ese movimiento ya está anulado.")
    if not movement.is_refund and movement.amount > balance.paid:
        raise VoidNotAllowedError("Antes hay que anular la devolución.")
