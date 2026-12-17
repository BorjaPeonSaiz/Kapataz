"""Modificar un presupuesto enviado: crea la versión siguiente en borrador (RF-PR-04, D4).

La versión enviada no cambia (KZQ02): la nueva copia su contenido con ids
nuevos, conservando el origen de cada precio, y el presupuesto vuelve a
borrador hasta que se envíe o se descarte. Deja el evento
``quote_version_created`` (ADR-035).
"""

from collections.abc import Callable
from dataclasses import replace
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.quotes.common import (
    QuoteView,
    quote_for_change,
    quote_view,
    record_event,
    with_new_ids,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.errors import InvalidQuoteTransitionError
from kapataz.domain.billing.ids import QuoteId, QuoteVersionId
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.clock import Clock


class ReviseQuote:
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
            if quote.status is QuoteStatus.DRAFT:
                # Un borrador ya se edita; con una versión nueva sin enviar, se sigue con ella.
                msg = "El presupuesto ya está en borrador."
                raise InvalidQuoteTransitionError(msg)
            sent = quote.current_version
            version = replace(
                sent,
                id=QuoteVersionId(self._new_id()),
                version=quote.revision_number,
                lines=with_new_ids(sent.lines, self._new_id),
                created_at=self._clock.now(),
                sent_at=None,
                valid_until=None,
                parties=None,
            )
            # El dominio decide si se puede (QuoteNotEditableError si ya no).
            saved = await uow.quotes.save(quote.revise(version))
            await record_event(
                uow,
                tenant_id=tenant_id,
                user_id=user_id,
                event_type=AuditEventType.QUOTE_VERSION_CREATED,
                quote=saved,
                clock=self._clock,
                new_id=self._new_id,
                details={"version": version.version},
            )
            view = await quote_view(uow, saved)
            await uow.commit()
        return view
