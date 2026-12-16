"""Descartar la versión nueva sin enviar: vuelve la enviada (D4 de ``docs/07``, P3).

Solo la versión n+1 de un enviado; la versión 1 de un borrador no se
descarta, porque sería borrar el presupuesto y su número (409
``cambio-de-estado-no-permitido``). Sin evento: la versión descartada no la
vio nadie (ADR-035).
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.quotes.common import QuoteView, quote_for_change, quote_view
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId


class DiscardQuoteVersion:
    def __init__(self, uow_factory: UnitOfWorkFactory, subscriptions: SubscriptionPort) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, quote_id: QuoteId, lock_version: int) -> QuoteView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await quote_for_change(uow, quote_id, lock_version)
            saved = await uow.quotes.save(quote.discard_new_version())
            view = await quote_view(uow, saved)
            await uow.commit()
        return view
