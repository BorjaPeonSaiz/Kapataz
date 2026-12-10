"""``pendientes_de_cobro(cliente_id?, solo_vencidas?)``: facturas emitidas sin cobrar (RF-FA-06).

Las reglas son del dominio (``domain.billing.payment``): lo pendiente
(``pending_balance``: lo cobrable menos sus cobros), qué factura sale
(``is_outstanding``: la sustituida por una rectificativa emitida no sale) y
cuántos días lleva vencida (``days_overdue``, con la fecha de hoy en España
del ``Clock``, RF-FA-14). Aquí se filtra, se ordena y se suma.

Una factura corregida por diferencias sale con lo suyo y la marca
``corrected_by_difference``, para que el agente lo diga: la diferencia no se
reparte entre las facturas que corrige (provisional hasta el Bloque 8, como
la regla de la sustituida; ``docs/pendientes.md``).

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
from kapataz.domain.billing.payment import days_overdue, is_outstanding, pending_balance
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
            pending = pending_balance(row.collectible, row.paid)
            if not is_outstanding(pending, substituted=row.substituted):
                continue
            overdue_days = days_overdue(row.due_date, today)
            if only_overdue and overdue_days is None:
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
                    days_overdue=overdue_days,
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
