"""Crear un presupuesto en borrador, ya numerado (RF-PR-01, RF-PR-05, ADR-034 P3).

El número sale de ``QuoteRepository.next_number`` (``MAX + 1`` con la
numeración de la cuenta, la serie y el año bloqueada) en la misma transacción
que el alta: dos altas a la vez reciben números distintos y seguidos. El
cliente se elige al crear y no cambia. Escribir exige la suscripción activa
(RN-12) y deja el evento ``quote_created`` (ADR-035).

``create_quote_in`` hace el alta dentro de una unidad de trabajo ya abierta:
la usa el ejecutor de ``proponer_presupuesto``
(``pending_actions.create_quote_from_proposal``) con el actor ``agent_confirmed``.
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.quotes.common import (
    QuoteDraftInput,
    QuoteView,
    build_version,
    quote_view,
    record_event,
    require_customer,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.audit.model import AuditActor, AuditEventType
from kapataz.domain.billing.ids import QuoteId, QuoteVersionId
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.quote import Quote
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.spain_time import spain_date


async def create_quote_in(
    uow: UnitOfWork,
    *,
    tenant_id: TenantId,
    user_id: UserId,
    customer_id: CustomerId,
    data: QuoteDraftInput,
    clock: Clock,
    new_id: Callable[[], UUID] = uuid4,
    pending_action_id: PendingActionId | None = None,
) -> Quote:
    """El alta en la transacción de ``uow``, con la cuenta ya fijada; sin ``commit``."""
    await require_customer(uow, customer_id)
    version = await build_version(
        uow,
        previous=None,
        version_id=QuoteVersionId(new_id()),
        number=1,
        data=data,
        clock=clock,
        new_line_id=new_id,
    )
    number = await uow.quotes.next_number(Series.quotes(), spain_date(clock.now()).year)
    quote = Quote.create_draft(
        id=QuoteId(new_id()),
        tenant_id=tenant_id,
        customer_id=customer_id,
        number=number,
        version=version,
        clock=clock,
    )
    await uow.quotes.add(quote)
    by_agent = pending_action_id is not None
    await record_event(
        uow,
        tenant_id=tenant_id,
        user_id=user_id,
        event_type=AuditEventType.QUOTE_CREATED,
        quote=quote,
        clock=clock,
        new_id=new_id,
        actor=AuditActor.AGENT_CONFIRMED if by_agent else AuditActor.USER,
        details={"pending_action_id": pending_action_id} if pending_action_id else None,
    )
    return quote


class CreateQuoteDraft:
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
        customer_id: CustomerId,
        data: QuoteDraftInput,
    ) -> QuoteView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await create_quote_in(
                uow,
                tenant_id=tenant_id,
                user_id=user_id,
                customer_id=customer_id,
                data=data,
                clock=self._clock,
                new_id=self._new_id,
            )
            view = await quote_view(uow, quote)
            await uow.commit()
        return view
