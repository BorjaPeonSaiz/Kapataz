"""Borrar un borrador de factura (RF-FA-01, RN-F-02; ``DELETE /api/invoices/{id}``).

No queda ninguna factura ni se pierde ningún número. Si era de un presupuesto,
su importe vuelve a estar pendiente de facturar. Una emitida no se borra.
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import (
    draft_for_change,
    record_event,
    refresh_quote,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.clock import Clock


class DeleteInvoiceDraft:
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
        self, tenant_id: TenantId, user_id: UserId, invoice_id: InvoiceId, lock_version: int
    ) -> None:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            draft = await draft_for_change(uow, invoice_id, lock_version)
            await uow.invoices.delete_draft(invoice_id)
            await refresh_quote(uow, draft)
            await record_event(
                uow,
                invoice=draft,
                user_id=user_id,
                event_type=AuditEventType.INVOICE_DRAFT_DELETED,
                clock=self._clock,
                new_id=self._new_id,
            )
            await uow.commit()
