"""``pendientes_de_cobro(cliente_id?, solo_vencidas?)``: facturas emitidas sin cobrar (RF-FA-06).

Lo pendiente de una factura es lo cobrable (total menos la retención de IRPF,
garantía incluida) menos sus cobros, como en ``domain.billing.payment``.
Vencida es la que tiene el vencimiento antes de hoy en España (``Clock``,
RF-FA-14).

Rectificativas (provisional hasta el Bloque 8, que decide cómo se cobra y se
corrige un cobro; ``docs/pendientes.md``):

- una factura sustituida por una rectificativa emitida no sale: lo que se
  cobra es la rectificativa, que sale con lo suyo;
- una factura corregida por diferencias sale con lo suyo y la marca
  ``corrected_by_difference``, para que el agente lo diga: la diferencia no
  se reparte entre las facturas que corrige.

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
    ref: SourceRef
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    collectible: Money
    paid: Money
    pending: Money
    due_date: date | None
    days_overdue: int | None
    corrected_by_difference: bool

    @property
    def overdue(self) -> bool:
        return self.days_overdue is not None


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
                customer_id=customer_id, limit=MAX_UNPAID_SCAN
            )
        items = []
        for row in rows:
            pending = row.collectible - row.paid
            if row.substituted or not pending.is_positive():
                continue
            overdue = row.due_date is not None and row.due_date < today
            if only_overdue and not overdue:
                continue
            items.append(
                OutstandingInvoice(
                    ref=row.ref,
                    customer_id=row.customer_id,
                    customer_name=row.customer_name,
                    collectible=row.collectible,
                    paid=row.paid,
                    pending=pending,
                    due_date=row.due_date,
                    days_overdue=(today - row.due_date).days if overdue and row.due_date else None,
                    corrected_by_difference=row.corrected_by_difference,
                )
            )
        return OutstandingPaymentsResult(
            today=today,
            items=tuple(items[:MAX_OUTSTANDING_ITEMS]),
            invoice_count=len(items),
            total_pending=sum_money(item.pending for item in items),
            overdue_pending=sum_money(item.pending for item in items if item.overdue),
            truncated=len(items) > MAX_OUTSTANDING_ITEMS or len(rows) >= MAX_UNPAID_SCAN,
        )
