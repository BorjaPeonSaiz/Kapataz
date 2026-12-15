"""Presupuesto propuesto por el agente contra PostgreSQL, con el rol de la app (ADR-018, P10).

El primer ejecutor real: una propuesta confirmada dos veces a la vez crea un
solo presupuesto, y una que ya no está al día no deja ni el cliente nuevo. El
precio sale del catálogo de la cuenta.
"""

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.application.use_cases.pending_actions.common import StaleProposalError
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.application.use_cases.pending_actions.create_quote_from_proposal import (
    CreateQuoteFromProposal,
)
from kapataz.application.use_cases.pending_actions.discard_pending_action import (
    DiscardPendingAction,
)
from kapataz.application.use_cases.quotes.quote_proposal import RequestedQuote, propose_quote
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId
from kapataz.domain.assistant.pending_action import PENDING_ACTION_TTL, PendingActionStatus
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import PriceSourceKind
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.spain_time import spain_date
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.assistant_support import add_agent_rows
from tests.billing_support import SEED_AT, create_account
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.pending_action_support import SIGNER, store, stored
from tests.proposal_support import LIGHT_POINT, quote_action, requested_line
from tests.quote_support import add_named_customer

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.req("RF-PR-03")]

LATER = SEED_AT + timedelta(minutes=2)
NEW_CUSTOMER = "Bernardo Quintana"


class Account:
    """Una cuenta con un usuario, su conversación y «punto de luz» a 45,00 € en el catálogo."""

    def __init__(self, factory, database) -> None:
        self.factory = factory
        self.database = database
        self.tenant_id = asyncio.run(create_account(factory))
        rows = add_agent_rows(database, self.tenant_id)
        self.conversation_id = rows.conversation_id
        self.user = AuthenticatedUser(
            user_id=rows.user_id,
            tenant_id=self.tenant_id,
            email="propuestas@example.com",
            session_id=SessionId(uuid4()),
        )
        asyncio.run(self._add_item())

    async def _add_item(self) -> None:
        async with self.factory() as uow:
            await uow.set_tenant(self.tenant_id)
            await uow.catalog.add(
                CatalogItem(
                    id=CatalogItemId(uuid4()),
                    tenant_id=self.tenant_id,
                    concept=LIGHT_POINT,
                    unit="ud",
                    reference_price=Money.of("45.00"),
                    origin=CatalogItemOrigin.MANUAL,
                    is_material=False,
                    created_at=SEED_AT,
                )
            )
            await uow.commit()

    def propose(self, customer):
        async def run():
            async with self.factory() as uow:
                await uow.set_tenant(self.tenant_id)
                proposal = await propose_quote(
                    uow,
                    RequestedQuote(customer=customer, lines=(requested_line(),)),
                    today=spain_date(SEED_AT),
                    at=SEED_AT,
                )
            action = quote_action(
                self.tenant_id,
                self.user.user_id,
                proposal,
                clock=FrozenClock(SEED_AT),
                conversation_id=self.conversation_id,
            )
            return await store(self.factory, action)

        return asyncio.run(run())

    def confirm(self) -> ConfirmPendingAction:
        clock = FrozenClock(LATER)
        return ConfirmPendingAction(
            self.factory,
            clock,
            SIGNER,
            PendingActionExecutors({ToolName.PROPOSE_QUOTE: CreateQuoteFromProposal(clock)}),
            FakeSubscriptions(),
        )

    def count(self, table: str) -> int:
        [row] = run_sql(
            self.database,
            APP_ROLE,
            f"SELECT count(*) FROM {table}",
            {},
            tenant_id=self.tenant_id,
        )
        return int(row[0])

    def live(self, conversation_id, *, at, tenant_id=None) -> int:
        async def run() -> int:
            async with self.factory() as uow:
                await uow.set_tenant(tenant_id or self.tenant_id)
                return await uow.pending_actions.count_live(conversation_id, at=at)

        return asyncio.run(run())


@pytest.fixture
def account(app_factory, database) -> Account:
    return Account(app_factory, database)


@pytest.mark.owasp("LLM06")
def test_dos_confirmaciones_a_la_vez_crean_un_solo_presupuesto(account, app_factory):
    customer_id = asyncio.run(add_named_customer(app_factory, account.tenant_id, "Ana Gil"))
    action = account.propose(customer_id)
    confirm = account.confirm()

    async def both():
        return await asyncio.gather(
            confirm.execute(account.user, action.id), confirm.execute(account.user, action.id)
        )

    first, second = asyncio.run(both())

    assert first == second
    assert first.status is PendingActionStatus.EXECUTED
    assert account.count("quotes") == 1
    rows = run_sql(
        account.database,
        APP_ROLE,
        "SELECT actor, event_type, subject_id FROM audit_events",
        {},
        tenant_id=account.tenant_id,
    )
    assert [tuple(row) for row in rows] == [("agent_confirmed", "quote_created", first.result.id)]

    async def line():
        async with app_factory() as uow:
            await uow.set_tenant(account.tenant_id)
            quote = await uow.quotes.get(first.result.id)
        return quote.current_version.lines[0]

    saved = asyncio.run(line())
    assert saved.unit_price == Money.of("45.00")
    assert saved.price_source.kind is PriceSourceKind.CATALOG


def test_si_ya_no_esta_al_dia_no_queda_ni_el_cliente_nuevo(account):
    action = account.propose(NEW_CUSTOMER)
    before = account.count("customers")
    run_sql(
        account.database,
        APP_ROLE,
        "UPDATE catalog_items SET reference_price = 6000",
        {},
        tenant_id=account.tenant_id,
    )

    with pytest.raises(StaleProposalError):
        asyncio.run(account.confirm().execute(account.user, action.id))

    assert account.count("customers") == before
    assert account.count("quotes") == 0
    assert asyncio.run(stored(account.factory, action)).status is PendingActionStatus.PENDING


def test_el_cliente_nuevo_se_crea_con_el_presupuesto(account):
    action = account.propose(NEW_CUSTOMER)
    before = account.count("customers")

    asyncio.run(account.confirm().execute(account.user, action.id))

    assert account.count("customers") == before + 1
    assert account.count("quotes") == 1


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_solo_cuentan_las_vivas_de_la_conversacion_y_de_la_cuenta(account, app_factory):
    # La conversación de prueba ya trae una propuesta pendiente (``add_agent_rows``).
    base = account.live(account.conversation_id, at=SEED_AT)
    kept, discarded = account.propose(NEW_CUSTOMER), account.propose(NEW_CUSTOMER)
    assert account.live(account.conversation_id, at=SEED_AT) == base + 2

    discard = DiscardPendingAction(app_factory, FrozenClock(LATER))
    asyncio.run(discard.execute(account.user, discarded.id))

    assert kept.status is PendingActionStatus.PENDING
    assert account.live(account.conversation_id, at=LATER) == base + 1
    assert account.live(account.conversation_id, at=SEED_AT + PENDING_ACTION_TTL) == 0
    assert account.live(UUID(int=99), at=LATER) == 0
    other = asyncio.run(create_account(app_factory))
    assert account.live(account.conversation_id, at=LATER, tenant_id=other) == 0
