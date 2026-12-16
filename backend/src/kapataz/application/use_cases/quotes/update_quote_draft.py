"""Guardar el borrador que se edita (RF-PR-02, RF-PR-04; ``PUT /api/quotes/{id}/draft``).

Solo un borrador (también la versión nueva de uno enviado): un enviado se
modifica con ``ReviseQuote`` y uno aceptado, rechazado, caducado o facturado
ya no se edita (``QuoteNotEditableError``). La pantalla manda el
``lock_version`` que leyó: si otra pestaña guardó antes, 409. La versión es la
misma, reescrita: conserva su id y su fecha de alta. Sin evento: editar un
borrador no es un hecho del registro (ADR-035).
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.quotes.common import (
    QuoteDraftInput,
    QuoteView,
    build_version,
    quote_for_change,
    quote_view,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.errors import QuoteNotEditableError
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.clock import Clock


class UpdateQuoteDraft:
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
        self, tenant_id: TenantId, quote_id: QuoteId, lock_version: int, data: QuoteDraftInput
    ) -> QuoteView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await quote_for_change(uow, quote_id, lock_version)
            if quote.status is not QuoteStatus.DRAFT:
                msg = "Solo se edita un borrador; para cambiar un enviado, modifícalo."
                raise QuoteNotEditableError(msg)
            current = quote.current_version
            version = await build_version(
                uow,
                previous=current,
                version_id=current.id,
                number=current.version,
                data=data,
                clock=self._clock,
                new_line_id=self._new_id,
            )
            saved = await uow.quotes.save(quote.revise(version))
            view = await quote_view(uow, saved)
            await uow.commit()
        return view
