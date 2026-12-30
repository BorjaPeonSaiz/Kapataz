"""Listar, reabrir y borrar conversaciones del chat (``docs/11`` §13.1, K21)."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.ports.agent import (
    AgentRunRecord,
    AgentStepRecord,
    ConversationNotFoundError,
    MessageRole,
)
from kapataz.application.use_cases.conversations import (
    MAX_SHOWN_MESSAGES,
    DeleteConversation,
    GetConversation,
    ListConversations,
)
from kapataz.application.use_cases.purge_expired_conversations import CONVERSATION_RETENTION
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.policy import AgentRoute
from kapataz.domain.assistant.tools import ToolName
from kapataz.infrastructure.clock import FrozenClock
from tests.assistant_support import propose
from tests.billing_support import SEED_AT
from tests.fakes.agent_store import InMemoryAgentStore
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RF-CO-01")

NOW = SEED_AT + timedelta(days=200)


class Chat:
    """Conversaciones en memoria, con la hora de cada mensaje a mano."""

    def __init__(self) -> None:
        self.store = InMemoryAgentStore()
        self.uow = MemoryUnitOfWorkFactory()
        self.user = _user()
        clock = FrozenClock(NOW)
        self.list = ListConversations(self.store, clock)
        self.get = GetConversation(self.store, self.uow, clock)
        self.delete = DeleteConversation(self.store)

    async def conversation(self, *texts: str, at=NOW, user=None) -> ConversationId:
        user = user or self.user
        conversation_id = ConversationId(uuid4())
        await self.store.create(user.tenant_id, user.user_id, conversation_id, at=at)
        for text in texts:
            await self.say(conversation_id, text, at=at, user=user)
        return conversation_id

    async def say(self, conversation_id, text, *, at=NOW, run_id=None, user=None) -> None:
        await self.store.append(
            (user or self.user).tenant_id,
            conversation_id,
            role=MessageRole.USER if run_id is None else MessageRole.ASSISTANT,
            content=text,
            agent_run_id=run_id,
            at=at,
        )

    async def run(self, conversation_id, *, tool: ToolName | None = None, valid=True) -> AgentRunId:
        run_id = AgentRunId(uuid4())
        await self.store.start_run(
            AgentRunRecord(
                id=run_id,
                tenant_id=self.user.tenant_id,
                user_id=self.user.user_id,
                conversation_id=conversation_id,
                route=AgentRoute.CHAT,
                prompt_version="chat-v1",
                prompt_hash="a" * 64,
                started_at=NOW,
            )
        )
        if tool is not None:
            await self.store.add_step(
                AgentStepRecord(
                    tenant_id=self.user.tenant_id,
                    agent_run_id=run_id,
                    position=0,
                    iteration=1,
                    tool=tool,
                    allowed=True,
                    valid=valid,
                    suspicious=False,
                    parameters={},
                    row_count=1,
                    duration_ms=1,
                    started_at=NOW,
                )
            )
        return run_id

    async def propose(self, conversation_id, run_id, *, at=NOW):
        user = self.user
        action = propose(user.tenant_id, user.user_id, conversation_id, run_id, at)
        async with self.uow() as uow:
            await uow.set_tenant(user.tenant_id)
            await uow.pending_actions.add(action)
            await uow.commit()
        return action.id


def _user(tenant_id: TenantId | None = None) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=UserId(uuid4()),
        tenant_id=tenant_id or TenantId(uuid4()),
        email="ana@example.com",
        session_id=SessionId(uuid4()),
    )


def test_lista_de_la_mas_reciente_a_la_mas_antigua_y_por_paginas():
    async def scenario():
        chat = Chat()
        ids = [
            await chat.conversation(f"Pregunta {n}", at=NOW - timedelta(days=n)) for n in range(3)
        ]
        first = await chat.list.execute(chat.user, limit=2)
        second = await chat.list.execute(chat.user, after=first.next_cursor, limit=2)
        assert [item.id for item in (*first.items, *second.items)] == ids
        assert first.items[0].opening == "Pregunta 0"
        assert second.next_cursor is None

    asyncio.run(scenario())


@pytest.mark.req("RNF-01")
def test_lo_vencido_no_se_ensena_aunque_no_haya_pasado_el_borrado_diario():
    async def scenario():
        chat = Chat()
        old = NOW - CONVERSATION_RETENTION - timedelta(minutes=1)
        expired = await chat.conversation("Vieja", at=old)
        alive = await chat.conversation("Vieja también", at=old)
        await chat.say(alive, "De hoy")

        page = await chat.list.execute(chat.user)
        assert [(item.id, item.opening) for item in page.items] == [(alive, "De hoy")]
        assert [m.text for m in (await chat.get.execute(chat.user, alive)).messages] == ["De hoy"]
        with pytest.raises(ConversationNotFoundError):
            await chat.get.execute(chat.user, expired)

    asyncio.run(scenario())


@pytest.mark.req("RF-CO-07")
@pytest.mark.parametrize(
    ("tool", "valid", "had_detail"),
    [
        (ToolName.TOTAL_INVOICED, True, True),
        # Lo que nunca salió en «Cómo lo he calculado»: rechazadas y propuestas.
        (ToolName.TOTAL_INVOICED, False, False),
        (ToolName.PROPOSE_PAYMENT, True, False),
        (None, True, False),
    ],
)
def test_dice_si_la_respuesta_tuvo_detalle(tool, valid, had_detail):
    async def scenario():
        chat = Chat()
        conversation_id = await chat.conversation("¿Cuánto he facturado?")
        run_id = await chat.run(conversation_id, tool=tool, valid=valid)
        await chat.say(conversation_id, "Mil euros.", run_id=run_id)

        question, answer = (await chat.get.execute(chat.user, conversation_id)).messages
        assert (question.role, question.had_detail) == (MessageRole.USER, False)
        assert (answer.role, answer.had_detail) == (MessageRole.ASSISTANT, had_detail)

    asyncio.run(scenario())


@pytest.mark.req("RN-04")
def test_cada_propuesta_va_con_su_respuesta_y_la_de_un_turno_cortado_va_sola():
    async def scenario():
        chat = Chat()
        conversation_id = await chat.conversation("Uno", at=NOW)
        cut = await chat.run(conversation_id)
        orphan = await chat.propose(conversation_id, cut, at=NOW + timedelta(minutes=1))
        await chat.say(conversation_id, "Dos", at=NOW + timedelta(minutes=2))
        run_id = await chat.run(conversation_id)
        proposal = await chat.propose(conversation_id, run_id, at=NOW + timedelta(minutes=3))
        await chat.say(conversation_id, "Aquí está", at=NOW + timedelta(minutes=4), run_id=run_id)
        last = await chat.propose(
            conversation_id, await chat.run(conversation_id), at=NOW + timedelta(minutes=5)
        )

        shown = (await chat.get.execute(chat.user, conversation_id)).messages
        assert [(m.text, m.proposal_id) for m in shown] == [
            ("Uno", None),
            ("", orphan),
            ("Dos", None),
            ("Aquí está", proposal),
            ("", last),
        ]

    asyncio.run(scenario())


def test_una_conversacion_muy_larga_ensena_solo_el_final():
    async def scenario():
        chat = Chat()
        texts = [f"Mensaje {n}" for n in range(MAX_SHOWN_MESSAGES + 1)]
        conversation_id = await chat.conversation(*texts)
        found = await chat.get.execute(chat.user, conversation_id)
        assert found.truncated
        assert [m.text for m in found.messages] == texts[1:]

    asyncio.run(scenario())


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_a01_ni_otro_usuario_ni_otra_cuenta_la_ven_o_la_borran():
    async def scenario():
        chat = Chat()
        conversation_id = await chat.conversation("Lo mío")
        for stranger in (_user(chat.user.tenant_id), _user()):
            assert (await chat.list.execute(stranger)).items == ()
            with pytest.raises(ConversationNotFoundError):
                await chat.get.execute(stranger, conversation_id)
            with pytest.raises(ConversationNotFoundError):
                await chat.delete.execute(stranger, conversation_id)

        await chat.delete.execute(chat.user, conversation_id)
        with pytest.raises(ConversationNotFoundError):
            await chat.get.execute(chat.user, conversation_id)

    asyncio.run(scenario())


@pytest.mark.parametrize("limit", [0, 101])
def test_el_tamano_de_la_pagina_tiene_limites(limit):
    chat = Chat()
    with pytest.raises(ValueError, match="de 1 a 100"):
        asyncio.run(chat.list.execute(chat.user, limit=limit))
