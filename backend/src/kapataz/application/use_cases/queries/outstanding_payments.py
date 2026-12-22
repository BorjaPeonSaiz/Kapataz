"""``pendientes_de_cobro(cliente_id?, solo_vencidas?)``: facturas emitidas sin cobrar (RF-FA-06).

El saldo es el del dominio (``InvoiceBalance``, ADR-037): el que comparte una
factura con sus rectificativas, en una sola fila. Vencido es solo lo vencido
hoy en España, no toda la factura (RF-FA-14).

Una factura corregida por diferencias lleva la marca
``corrected_by_difference``, para que el agente diga por qué lo que queda no es
su total.

El histórico no sabe de cobros y no sale.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Final

from kapataz.application.ports.billing_queries import SourceRef
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.queries.common import require_customer, today_in
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

# Facturas sin cobrar que se miran como mucho; más sería una cuenta con un problema serio.
MAX_UNPAID_SCAN: Final = 500
# Facturas que se devuelven; los totales cuentan todas las miradas.
MAX_OUTSTANDING_ITEMS: Final = 50


@dataclass(frozen=True, slots=True, kw_only=True)
class OutstandingInvoice:
    """``due_date`` es la de lo más antiguo sin cobrar, ya vencido o no."""

    ref: SourceRef
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    collectible: Money
    paid: Money
    pending: Money
    overdue_amount: Money
    due_date: date | None
    days_overdue: int | None
    corrected_by_difference: bool

    @property
    def overdue(self) -> bool:
        return self.overdue_amount.is_positive()


@dataclass(frozen=True, slots=True, kw_only=True)
class OutstandingPaymentsResult:
    """Del vencimiento más antiguo al más reciente; sin vencimiento, al final."""

    today: date
    items: tuple[OutstandingInvoice, ...]
    invoice_count: int
    total_pending: Money
    overdue_pending: Money
    truncated: bool


class ListOutstandingPayments:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self,
        tenant_id: TenantId,
        *,
        customer_id: CustomerId | None = None,
        only_overdue: bool = False,
    ) -> OutstandingPaymentsResult:
        today = today_in(self._clock)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_customer(uow, customer_id)
            rows = await uow.billing_queries.unpaid_invoices(
                customer_id=customer_id, limit=MAX_UNPAID_SCAN, today=today
            )
        items = [
            OutstandingInvoice(
                ref=row.ref,
                customer_id=row.customer_id,
                customer_name=row.customer_name,
                collectible=row.balance.collectible,
                paid=row.balance.paid,
                pending=row.balance.pending,
                overdue_amount=row.balance.overdue,
                due_date=row.balance.next_due,
                days_overdue=row.balance.days_overdue(today),
                corrected_by_difference=row.corrected_by_difference,
            )
            for row in rows
            if row.balance.is_overdue or not only_overdue
        ]
        return OutstandingPaymentsResult(
            today=today,
            items=tuple(items[:MAX_OUTSTANDING_ITEMS]),
            invoice_count=len(items),
            total_pending=sum_money(item.pending for item in items),
            overdue_pending=sum_money(item.overdue_amount for item in items),
            truncated=len(items) > MAX_OUTSTANDING_ITEMS or len(rows) >= MAX_UNPAID_SCAN,
        )
