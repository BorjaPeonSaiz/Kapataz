"""Enviar un presupuesto: el usuario lo comparte o lo descarga (RF-PR-08, D1, D2).

El dominio comprueba que no falta nada (422 ``faltan-datos-para-enviar`` con
la lista ``missing``, también ``issuer`` si no hay «Mis datos») y fija la
versión con la hora del envío, que es la fecha del presupuesto. Con ella se
copian las partes, para que el PDF que recibe el cliente no cambie después
(D11, ADR-010). No se revierte. Deja el evento
``quote_sent`` (ADR-035) y encola su indexado en la misma transacción: desde que
el worker lo procesa, sale al buscar trabajos parecidos (ADR-007, «Bloque 7»).

``seed_demo`` usa este mismo caso de uso, con un reloj fijado en la fecha de
cada presupuesto de la demostración.
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.quotes.common import (
    QuoteView,
    quote_customer,
    quote_for_change,
    quote_view,
    record_event,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.party import SentParties
from kapataz.domain.clock import Clock


class SendQuote:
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
            parties = SentParties.of(await quote_customer(uow, quote), await uow.professional.get())
            saved = await uow.quotes.save(quote.send(clock=self._clock, parties=parties))
            await record_event(
                uow,
                tenant_id=tenant_id,
                user_id=user_id,
                event_type=AuditEventType.QUOTE_SENT,
                quote=saved,
                clock=self._clock,
                new_id=self._new_id,
                details={"version": saved.current_version.version},
            )
            await uow.indexing_queue.enqueue_quote(tenant_id, quote_id)
            view = await quote_view(uow, saved)
            await uow.commit()
        return view
