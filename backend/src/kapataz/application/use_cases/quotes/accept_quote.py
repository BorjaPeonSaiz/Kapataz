"""Aceptar un presupuesto enviado: El cliente lo ha aceptado (RF-PR-04, ADR-034).

Solo desde el formulario, nunca por el agente: el registro solo admite el
actor ``user`` para este evento. Con una versión nueva sin enviar, 409
``version-nueva-sin-enviar`` (D4). Deja el evento ``quote_accepted`` (ADR-035).
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.quotes.common import (
    QuoteView,
    quote_for_change,
    quote_view,
    record_event,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.clock import Clock


class AcceptQuote:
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
        self, tenant_id: TenantId, user_id: UserId, quote_id: QuoteId, lock_version: int
    ) -> QuoteView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await quote_for_change(uow, quote_id, lock_version)
            saved = await uow.quotes.save(quote.accept())
            await record_event(
                uow,
                tenant_id=tenant_id,
                user_id=user_id,
                event_type=AuditEventType.QUOTE_ACCEPTED,
                quote=saved,
                clock=self._clock,
                new_id=self._new_id,
                details={"version": saved.current_version.version},
            )
            view = await quote_view(uow, saved)
            await uow.commit()
        return view
