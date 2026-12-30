"""Listar, reabrir y borrar conversaciones con PostgreSQL y RLS (K21, ADR-024, ADR-030)."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.ports.agent import ConversationNotFoundError, MessageRole
from kapataz.application.use_cases.conversations import (
    DeleteConversation,
    GetConversation,
    ListConversations,
)
from kapataz.application.use_cases.purge_expired_conversations import CONVERSATION_RETENTION
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, UserId
from kapataz.domain.assistant.ids import ConversationId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.persistence.agent_store import PostgresAgentStore
from tests.assistant_support import add_agent_rows
from tests.billing_support import SEED_AT, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

pytestmark = pytest.mark.req("RF-CO-01")

CLOCK = FrozenClock(SEED_AT + timedelta(minutes=10))


def _user(tenant_id, user_id) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=user_id,
        tenant_id=tenant_id,
        email="ana@example.com",
        session_id=SessionId(uuid4()),
    )


def _owner(tenant_id, rows) -> AuthenticatedUser:
    return _user(tenant_id, rows.user_id)


@pytest.fixture
def account(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    return tenant_id, add_agent_rows(database, tenant_id)


@pytest.fixture
def agent_store(database):
    return PostgresAgentStore(database.engine(APP_ROLE))


@pytest.mark.req("RF-CO-07")
@pytest.mark.req("RN-04")
def test_se_lista_y_se_reabre_con_su_propuesta(account, agent_store, app_factory):
    tenant_id, rows = account
    user = _owner(tenant_id, rows)
    [listed] = asyncio.run(ListConversations(agent_store, CLOCK).execute(user)).items
    assert (listed.id, listed.last_message_at) == (rows.conversation_id, SEED_AT)
    assert listed.opening == "¿Cuánto le facturé a Marta López este año?"

    found = asyncio.run(
        GetConversation(agent_store, app_factory, CLOCK).execute(user, rows.conversation_id)
    )
    assert [(m.role, m.proposal_id, m.had_detail) for m in found.messages] == [
        (MessageRole.USER, None, False),
        (MessageRole.ASSISTANT, rows.pending_action_id, True),
    ]


def test_pagina_sin_repetir_ni_saltar_las_de_la_misma_hora(account, agent_store):
    tenant_id, rows = account
    user = _owner(tenant_id, rows)
    ids = {rows.conversation_id}

    async def more():
        for _ in range(4):
            conversation_id = ConversationId(uuid4())
            await agent_store.create(tenant_id, user.user_id, conversation_id, at=SEED_AT)
            await agent_store.append(
                tenant_id,
                conversation_id,
                role=MessageRole.USER,
                content="Otra",
                agent_run_id=None,
                at=SEED_AT,
            )
            ids.add(conversation_id)

    asyncio.run(more())
    listing = ListConversations(agent_store, CLOCK)
    seen, cursor = [], None
    for _ in range(3):
        page = asyncio.run(listing.execute(user, after=cursor, limit=2))
        seen += [item.id for item in page.items]
        cursor = page.next_cursor
    assert cursor is None
    assert len(seen) == 5
    assert set(seen) == ids


@pytest.mark.req("RNF-01")
def test_lo_vencido_no_se_lista(account, agent_store):
    tenant_id, rows = account
    late = FrozenClock(SEED_AT + CONVERSATION_RETENTION + timedelta(seconds=1))
    page = asyncio.run(ListConversations(agent_store, late).execute(_owner(tenant_id, rows)))
    assert page.items == ()


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_a01_solo_la_borra_su_usuario_y_la_traza_se_queda(
    account, agent_store, app_factory, database
):
    tenant_id, rows = account
    other_tenant = asyncio.run(create_account(app_factory))
    strangers = [_user(tenant_id, UserId(uuid4())), _user(other_tenant, rows.user_id)]
    for stranger in strangers:
        deleted = asyncio.run(
            agent_store.delete(stranger.tenant_id, stranger.user_id, rows.conversation_id)
        )
        assert not deleted
        assert asyncio.run(ListConversations(agent_store, CLOCK).execute(stranger)).items == ()
        with pytest.raises(ConversationNotFoundError):
            asyncio.run(
                GetConversation(agent_store, app_factory, CLOCK).execute(
                    stranger, rows.conversation_id
                )
            )

    asyncio.run(
        DeleteConversation(agent_store).execute(_owner(tenant_id, rows), rows.conversation_id)
    )
    [state] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT count(*) FROM conversations WHERE id = :conversation), "
        "(SELECT count(*) FROM conversation_messages WHERE conversation_id = :conversation), "
        "(SELECT count(*) FROM pending_actions WHERE conversation_id = :conversation), "
        "(SELECT conversation_id IS NULL FROM agent_runs WHERE id = :run)",
        {"conversation": rows.conversation_id, "run": rows.agent_run_id},
    )
    assert tuple(state) == (0, 0, 0, True)
