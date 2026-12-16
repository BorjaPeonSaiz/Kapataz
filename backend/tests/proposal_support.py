"""Presupuestos propuestos por el agente para las pruebas (D5, S6-15).

Datos sintéticos (ADR-020): el concepto «punto de luz» aparece en 12 facturas
con mediana 45,00 €, como en el escenario de ``docs/01-especificacion.md`` §5.
"""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from kapataz.application.use_cases.quotes.quote_proposal import (
    QuoteProposal,
    RequestedLine,
    RequestedQuote,
    propose_quote,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.spain_time import spain_date
from kapataz.infrastructure.clock import FrozenClock
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.pending_action_support import SIGNER
from tests.price_support import price_sample

CUSTOMER_NAME = "Ana Gil"
LIGHT_POINT = "Punto de luz"
# Seis por debajo y seis por encima: la mediana es 45,00 €.
TWELVE_PRICES = (*("44.00",) * 5, "44.50", "45.50", *("46.00",) * 5)


def with_price_history(
    factory: MemoryUnitOfWorkFactory, *amounts: str, today: date, unit: str | None = "ud"
) -> MemoryUnitOfWorkFactory:
    """Deja guionizadas las muestras de ``LIGHT_POINT``: el doble las da para cualquier concepto."""
    factory.billing_queries.samples = tuple(
        price_sample(LIGHT_POINT, amount, issued=today - timedelta(days=day), unit=unit)
        for day, amount in enumerate(amounts, start=1)
    )
    return factory


def requested_line(
    description: str = LIGHT_POINT, quantity: str = "3", unit: str | None = "ud"
) -> RequestedLine:
    return RequestedLine(description=description, quantity=Quantity(Decimal(quantity)), unit=unit)


async def proposed(
    factory: MemoryUnitOfWorkFactory, tenant_id: TenantId, requested: RequestedQuote, *, clock
) -> QuoteProposal:
    now = clock.now()
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        return await propose_quote(uow, requested, today=spain_date(now), at=now)


def quote_action(
    tenant_id: TenantId,
    user_id: UserId,
    proposal: QuoteProposal,
    *,
    clock: FrozenClock,
    conversation_id: ConversationId | None = None,
) -> PendingAction:
    return PendingAction.propose(
        id=PendingActionId(uuid4()),
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_id=conversation_id or ConversationId(uuid4()),
        agent_run_id=None,
        tool=ToolName.PROPOSE_QUOTE,
        arguments=proposal.to_payload(),
        clock=clock,
        signer=SIGNER,
    )
