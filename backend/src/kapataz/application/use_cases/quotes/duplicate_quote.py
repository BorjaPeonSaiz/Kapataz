"""Duplicar un presupuesto en un borrador nuevo, para el mismo cliente u otro (§5.9 de ``docs/07``).

El dominio copia la versión actual y cada línea con precio cita el
presupuesto del que sale (RN-06). El destinatario y la vivienda solo se
copian para el mismo cliente. Número nuevo en la misma transacción
(``next_number``). Deja ``quote_created`` con ``source_quote_id`` (ADR-035).
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.quotes.common import (
    QuoteView,
    own_quote,
    quote_view,
    record_event,
    require_customer,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.numbering import Series
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.spain_time import spain_date


class DuplicateQuote:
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
        self,
        tenant_id: TenantId,
        user_id: UserId,
        quote_id: QuoteId,
        customer_id: CustomerId | None = None,
    ) -> QuoteView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            source = await own_quote(uow, quote_id)
            target = source.customer_id if customer_id is None else customer_id
            await require_customer(uow, target)
            number = await uow.quotes.next_number(
                Series.quotes(), spain_date(self._clock.now()).year
            )
            copy = source.duplicate(
                id=QuoteId(self._new_id()),
                number=number,
                customer_id=target,
                version_id=QuoteVersionId(self._new_id()),
                new_line_id=lambda: QuoteLineId(self._new_id()),
                clock=self._clock,
            )
            await uow.quotes.add(copy)
            await record_event(
                uow,
                tenant_id=tenant_id,
                user_id=user_id,
                event_type=AuditEventType.QUOTE_CREATED,
                quote=copy,
                clock=self._clock,
                new_id=self._new_id,
                details={"source_quote_id": source.id},
            )
            view = await quote_view(uow, copy)
            await uow.commit()
        return view
