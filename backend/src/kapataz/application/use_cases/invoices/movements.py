"""Cobros, devoluciones y anulaciones de una factura (RF-FA-06, RN-F-10, ADR-037).

Las tres operaciones bloquean la cabeza de la cadena de la cuenta, la misma
fila que bloquea toda emisión: así ni dos cobros a la vez, ni un cobro y una
rectificativa, calculan el saldo con datos viejos. Los topes son del grupo de
facturas que comparten saldo.

Un cobro no se edita: se anula, sigue a la vista, y se apunta el bueno.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import (
    InvoiceView,
    Settlement,
    invoice_view,
    own_invoice,
    record_event,
    settlement_of,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.balance import check_payment, check_refund, check_void, substitutions
from kapataz.domain.billing.errors import (
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
    PaymentNotFoundError,
)
from kapataz.domain.billing.ids import InvoiceId, PaymentId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.payment import Payment, PaymentKind, PaymentMethod, check_paid_at
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date


@dataclass(frozen=True, slots=True, kw_only=True)
class MovementInput:
    kind: PaymentKind
    amount: Money
    paid_at: date
    method: PaymentMethod


async def _locked(
    uow: UnitOfWork, invoice_id: InvoiceId, *, today: date
) -> tuple[Invoice, Settlement]:
    """La factura emitida y su saldo, que ya no cambia hasta el final."""
    await uow.billing_chain.lock_head()
    invoice = await own_invoice(uow, invoice_id)
    if not invoice.is_issued:
        raise InvoiceNotIssuedError("Un borrador no tiene cobros.")
    return invoice, await settlement_of(uow, invoice, today=today)


class RegisterMovement:
    """Apunta un cobro o una devolución sobre una factura emitida."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._new_id = new_id

    async def execute(
        self, tenant_id: TenantId, user_id: UserId, invoice_id: InvoiceId, data: MovementInput
    ) -> InvoiceView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            movement = await register_movement_in(
                uow,
                tenant_id=tenant_id,
                user_id=user_id,
                invoice_id=invoice_id,
                data=data,
                clock=self._clock,
                new_id=self._new_id,
            )
            invoice = await own_invoice(uow, movement.invoice_id)
            view = await invoice_view(uow, invoice, today=spain_date(movement.created_at))
            await uow.commit()
        return view


async def register_movement_in(
    uow: UnitOfWork,
    *,
    tenant_id: TenantId,
    user_id: UserId,
    invoice_id: InvoiceId,
    data: MovementInput,
    clock: Clock,
    new_id: Callable[[], UUID],
    pending_action_id: PendingActionId | None = None,
) -> Payment:
    """Apunta el movimiento en la transacción de ``uow``, con los topes del saldo; sin ``commit``.

    Con ``pending_action_id``, lo apunta una propuesta del agente ya confirmada
    (ADR-018): las mismas reglas que el formulario (RN-F-10).
    """
    now = clock.now()
    today = spain_date(now)
    invoice, settlement = await _locked(uow, invoice_id, today=today)
    substitute = substitutions(settlement.group).get(invoice_id)
    if substitute is not None:
        raise InvoiceSubstitutedError(substitute)
    check_paid_at(data.paid_at, today)
    movement = Payment(
        id=PaymentId(new_id()),
        tenant_id=tenant_id,
        invoice_id=invoice_id,
        amount=data.amount,
        paid_at=data.paid_at,
        method=data.method,
        created_at=now,
        kind=data.kind,
    )
    if movement.is_refund:
        check_refund(settlement.balance, movement.amount)
    else:
        check_payment(settlement.balance, movement.amount)
    await uow.payments.add(movement)
    await record_event(
        uow,
        invoice=invoice,
        user_id=user_id,
        event_type=(
            AuditEventType.REFUND_REGISTERED
            if movement.is_refund
            else AuditEventType.PAYMENT_REGISTERED
        ),
        clock=clock,
        new_id=new_id,
        details={"payment_id": movement.id, "method": movement.method.value},
        pending_action_id=pending_action_id,
    )
    return movement


class VoidMovement:
    """Anula un cobro o una devolución mal apuntados, una vez y sin vuelta atrás.

    Vale desde cualquiera de las facturas que comparten saldo, también desde
    una sustituida: sus cobros siguen contando.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._new_id = new_id

    async def execute(
        self, tenant_id: TenantId, user_id: UserId, invoice_id: InvoiceId, payment_id: PaymentId
    ) -> InvoiceView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            now = self._clock.now()
            today = spain_date(now)
            invoice, settlement = await _locked(uow, invoice_id, today=today)
            movement = next((m for m in settlement.movements if m.id == payment_id), None)
            if movement is None:
                raise PaymentNotFoundError("El cobro no es de esa factura.")
            check_void(movement, settlement.balance)
            await uow.payments.void(payment_id, user_id, now)
            # En la historia de la factura en la que se apuntó.
            noted_on = next(i for i in settlement.group if i.id == movement.invoice_id)
            await record_event(
                uow,
                invoice=noted_on,
                user_id=user_id,
                event_type=AuditEventType.PAYMENT_VOIDED,
                clock=self._clock,
                new_id=self._new_id,
                details={"payment_id": payment_id},
            )
            view = await invoice_view(uow, invoice, today=today)
            await uow.commit()
        return view
