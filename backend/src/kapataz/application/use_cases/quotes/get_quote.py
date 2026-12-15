"""Un presupuesto de la cuenta con todas sus versiones (RF-PR-04). Uno de otra cuenta no existe."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.quotes.common import QuoteView, own_quote, quote_view
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId


class GetQuote:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, quote_id: QuoteId) -> QuoteView:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await quote_view(uow, await own_quote(uow, quote_id))
