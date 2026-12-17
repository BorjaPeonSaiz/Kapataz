"""Dos confirmaciones a la vez de la misma factura o del mismo cobro, contra PostgreSQL (ADR-018).

En memoria ya se prueba que Confirmar vuelve a validar (S6-15). Aquí, con dos
conexiones de verdad, que el bloqueo de la fila lo hace cierto también cuando
las dos transacciones están abiertas a la vez:

- dos propuestas de cobro por todo lo pendiente de la misma factura: la
  cabeza de la cadena, que bloquea todo cobro, deja pasar solo una;
- dos propuestas de la factura completa de la misma obra: el presupuesto,
  bloqueado, deja crear un solo borrador;
- la misma propuesta confirmada dos veces (doble clic): un solo cobro.

Las dos primeras esperan, con una barrera, a que las dos confirmaciones hayan
bloqueado su propuesta antes de seguir: así se cruzan siempre. La que pierde
sale con ``StaleProposalError`` (409 ``propuesta-desactualizada``) y su
propuesta sigue pendiente, sin nada a medias.
"""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.invoice_drafters import (
    InvoiceProposalDrafter,
    PaymentProposalDrafter,
)
from kapataz.application.agent.tool_specs import ProposeInvoiceArgs, ProposePaymentArgs
from kapataz.application.use_cases.pending_actions.common import StaleProposalError
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.bootstrap import build_action_executors
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId
from kapataz.domain.assistant.ids import AgentRunId, PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction, PendingActionStatus
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.codes import RecipientType
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.assistant_support import add_agent_rows
from tests.billing_support import add_accepted_quote, add_customer, add_draft, create_account
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.conftest import ISSUE_AT, issue_use_case, run_sql
from tests.pending_action_support import SIGNER, store, stored

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.owasp("LLM06")]

PROPOSED_AT = ISSUE_AT + timedelta(hours=1)
CONFIRMED_AT = PROPOSED_AT + timedelta(minutes=2)
MAX_WAIT_S = 20


def _locking_together(factory, parties: int):
    """La misma unidad de trabajo, pero nadie sigue hasta que todos han bloqueado su propuesta."""
    barrier = asyncio.Barrier(parties)

    @asynccontextmanager
    async def open_unit_of_work():
        async with factory() as uow:
            lock = uow.pending_actions.get_for_update

            async def lock_and_wait(action_id):
                action = await lock(action_id)
                await barrier.wait()
                return action

            uow.pending_actions.get_for_update = lock_and_wait
            yield uow

    return open_unit_of_work


class Account:
    """Una cuenta con su usuario, una conversación con el agente y un cliente."""

    def __init__(self, factory, database) -> None:
        self.factory = factory
        self.database = database
        self.tenant_id = asyncio.run(create_account(factory))
        rows = add_agent_rows(database, self.tenant_id)
        self.conversation_id = rows.conversation_id
        self.user = AuthenticatedUser(
            user_id=rows.user_id,
            tenant_id=self.tenant_id,
            email="a-la-vez@example.com",
            session_id=SessionId(uuid4()),
        )
        self.customer_id = asyncio.run(add_customer(factory, self.tenant_id))

    def context(self, **resolved) -> ToolContext:
        return ToolContext(
            tenant_id=self.tenant_id,
            user_id=self.user.user_id,
            conversation_id=self.conversation_id,
            agent_run_id=AgentRunId(uuid4()),
            now=PROPOSED_AT,
            today=PROPOSED_AT.date(),
            resolved=resolved,
            user_amounts=frozenset(),
        )

    def propose(self, tool: ToolName, drafter, arguments, context: ToolContext) -> PendingAction:
        async def run() -> PendingAction:
            async with self.factory() as uow:
                await uow.set_tenant(self.tenant_id)
                draft = await drafter.draft(uow, context, arguments)
            action = PendingAction.propose(
                id=PendingActionId(uuid4()),
                tenant_id=self.tenant_id,
                user_id=self.user.user_id,
                conversation_id=self.conversation_id,
                agent_run_id=None,
                tool=tool,
                arguments=draft.payload,
                clock=FrozenClock(PROPOSED_AT),
                signer=SIGNER,
            )
            return await store(self.factory, action)

        return asyncio.run(run())

    def confirm_all(self, *actions: PendingAction, together: bool) -> list[object]:
        """Las confirma a la vez; devuelve la propuesta ejecutada o el error de cada una."""
        factory = _locking_together(self.factory, len(actions)) if together else self.factory
        clock = FrozenClock(CONFIRMED_AT)
        confirm = ConfirmPendingAction(
            factory, clock, SIGNER, build_action_executors(clock), FakeSubscriptions()
        )

        async def run() -> list[object]:
            calls = (confirm.execute(self.user, action.id) for action in actions)
            return await asyncio.wait_for(
                asyncio.gather(*calls, return_exceptions=True), MAX_WAIT_S
            )

        return asyncio.run(run())

    def rows(self, statement: str) -> list[tuple[object, ...]]:
        return [
            tuple(row)
            for row in run_sql(self.database, APP_ROLE, statement, {}, tenant_id=self.tenant_id)
        ]

    def status(self, action: PendingAction) -> PendingActionStatus:
        return asyncio.run(stored(self.factory, action)).status


@pytest.fixture
def account(app_factory, database) -> Account:
    return Account(app_factory, database)


def _outcomes(results: list[object]) -> Counter[str]:
    return Counter(
        type(result).__name__ if isinstance(result, BaseException) else "executed"
        for result in results
    )


def _issued_invoice(account: Account):
    draft = asyncio.run(add_draft(account.factory, account.tenant_id, account.customer_id))
    return asyncio.run(issue_use_case(account.factory).execute(account.tenant_id, draft)).invoice


def _payment(account: Account, invoice) -> PendingAction:
    # Sin importe: el cobro es todo lo que queda, sin cifras del usuario.
    arguments = ProposePaymentArgs.model_validate({"factura_id": "f1", "forma": "transferencia"})
    context = account.context(factura_id=invoice.id)
    return account.propose(ToolName.PROPOSE_PAYMENT, PaymentProposalDrafter(), arguments, context)


@pytest.mark.req("RN-F-10")
@pytest.mark.req("RF-FA-06")
def test_dos_cobros_por_todo_lo_pendiente_a_la_vez_apuntan_uno(account):
    invoice = _issued_invoice(account)
    first, second = _payment(account, invoice), _payment(account, invoice)

    results = account.confirm_all(first, second, together=True)

    assert _outcomes(results) == Counter({"executed": 1, "StaleProposalError": 1})
    [(amount,)] = account.rows("SELECT amount FROM payments")
    # En céntimos, como guarda la base de datos los importes.
    assert amount == int(invoice.totals.collectible.amount * 100)
    assert account.rows(
        "SELECT actor, event_type FROM audit_events WHERE event_type = 'payment_registered'"
    ) == [("agent_confirmed", "payment_registered")]
    executed = next(r for r in results if isinstance(r, PendingAction))
    lost = second if executed.id == first.id else first
    assert account.status(lost) is PendingActionStatus.PENDING


@pytest.mark.req("RN-F-10")
@pytest.mark.req("RF-FA-06")
def test_la_misma_propuesta_de_cobro_confirmada_dos_veces_apunta_un_cobro(account):
    invoice = _issued_invoice(account)
    action = _payment(account, invoice)

    first, second = account.confirm_all(action, action, together=False)

    assert isinstance(first, PendingAction)
    assert first == second
    assert first.status is PendingActionStatus.EXECUTED
    assert len(account.rows("SELECT id FROM payments")) == 1


@pytest.mark.req("RF-FA-01")
@pytest.mark.req("RF-FA-03")
def test_dos_facturas_de_la_misma_obra_a_la_vez_crean_un_borrador(account):
    version = asyncio.run(
        add_accepted_quote(
            account.factory,
            account.tenant_id,
            account.customer_id,
            recipient_type=RecipientType.PRIVATE,
            dwelling_over_two_years=True,
        )
    )
    [(quote_id,)] = account.rows(f"SELECT quote_id FROM quote_versions WHERE id = '{version.id}'")
    arguments = ProposeInvoiceArgs.model_validate({"presupuesto_id": "p1", "fase": "completa"})
    context = account.context(presupuesto_id=quote_id)
    first, second = (
        account.propose(ToolName.PROPOSE_INVOICE, InvoiceProposalDrafter(), arguments, context)
        for _ in range(2)
    )

    results = account.confirm_all(first, second, together=True)

    assert _outcomes(results) == Counter({"executed": 1, "StaleProposalError": 1})
    assert account.rows("SELECT status, phase_type FROM invoices") == [("draft", "full")]
    assert all(
        not isinstance(r, BaseException) or isinstance(r, StaleProposalError) for r in results
    )
