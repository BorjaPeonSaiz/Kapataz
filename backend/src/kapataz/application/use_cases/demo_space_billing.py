"""Envíos, emisiones y cobros de ejemplo, después de cargar el espacio (RF-CF-04).

Se hacen con los casos de uso de la app, como los haría el usuario, y cada uno
con el reloj en su fecha: los números, la cadena de registros (RN-F-07) y el
registro de eventos (ADR-035) quedan como en la app. Cada emisión va en su
transacción, porque la base de datos solo admite una por transacción; por eso
no caben en la de la carga.

Trabaja en la cuenta que recibe, sea cual sea, así que la API no lo importa
(S3-R-03): llega a él a través de ``SetUpDemoSpace``.
"""

from dataclasses import dataclass
from datetime import datetime

from kapataz.application.ports.fiscal import BillingRecordSubmissionPort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.demo_space import DemoBilling, DemoInvoice, start_of_day
from kapataz.application.use_cases.invoices.movements import MovementInput, RegisterMovement
from kapataz.application.use_cases.issue_invoice import IssueInvoice
from kapataz.application.use_cases.quotes.send_quote import SendQuote
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.billing.billing_record import SystemInfo
from kapataz.domain.billing.payment import PaymentKind


class DemoBillingError(Exception):
    """La emisión de ejemplo no ha dado el número que esperan los datos."""


@dataclass(frozen=True, slots=True)
class _ClockAt:
    at: datetime

    def now(self) -> datetime:
        return self.at


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoBiller:
    """Con qué se emite. ``system`` es el bloque SistemaInformatico de los registros (ADR-012)."""

    uow_factory: UnitOfWorkFactory
    subscriptions: SubscriptionPort
    submission: BillingRecordSubmissionPort
    system: SystemInfo

    async def bill(self, tenant_id: TenantId, user_id: UserId, billing: DemoBilling) -> None:
        """Envía los presupuestos y emite las facturas, con sus cobros, como ``user_id``."""
        for quote in billing.quotes_to_send:
            send = SendQuote(self.uow_factory, _ClockAt(quote.created_at), self.subscriptions)
            await send.execute(tenant_id, user_id, quote.id, quote.lock_version)
        for item in billing.invoices:
            await self._issue(tenant_id, user_id, item)

    async def _issue(self, tenant_id: TenantId, user_id: UserId, item: DemoInvoice) -> None:
        async with self.uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.invoices.add_draft(item.draft)
            await uow.commit()
        issue = IssueInvoice(
            self.uow_factory,
            _ClockAt(item.draft.created_at),
            self.subscriptions,
            self.submission,
            self.system,
            # Aunque la cuenta pudiera emitir de verdad, esto solo emite en la demostración (RN-13).
            real_invoicing=False,
        )
        issued = (await issue.execute(tenant_id, user_id, item.draft.id, None)).invoice
        if issued.number != item.number:
            msg = f"La factura de ejemplo salió con el número {issued.number}, no {item.number}."
            raise DemoBillingError(msg)
        for payment in item.payments:
            register = RegisterMovement(
                self.uow_factory, _ClockAt(start_of_day(payment.paid_at)), self.subscriptions
            )
            await register.execute(
                tenant_id,
                user_id,
                issued.id,
                MovementInput(
                    kind=PaymentKind.PAYMENT,
                    amount=payment.amount,
                    paid_at=payment.paid_at,
                    method=payment.method,
                ),
            )
