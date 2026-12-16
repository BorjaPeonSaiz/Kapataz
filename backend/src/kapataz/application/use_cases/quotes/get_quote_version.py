"""Una versión concreta de un presupuesto, en solo lectura (``/presupuestos/:id/versiones/:n``)."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.quotes.common import (
    QuoteVersionNotFoundError,
    QuoteView,
    quote_view,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.quote import QuoteVersion


class GetQuoteVersion:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, tenant_id: TenantId, quote_id: QuoteId, number: int
    ) -> tuple[QuoteView, QuoteVersion]:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await uow.quotes.get(quote_id)
            version = (
                None
                if quote is None
                else next((v for v in quote.versions if v.version == number), None)
            )
            if quote is None or version is None:
                raise QuoteVersionNotFoundError("Esa versión del presupuesto no existe.")
            return await quote_view(uow, quote), version
