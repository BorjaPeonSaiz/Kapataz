"""Leer una factura o un borrador (``GET /api/invoices/{id}``)."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.invoices.common import InvoiceView, invoice_view, own_invoice
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date


class GetInvoice:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId, invoice_id: InvoiceId) -> InvoiceView:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            invoice = await own_invoice(uow, invoice_id)
            return await invoice_view(uow, invoice, today=spain_date(self._clock.now()))
