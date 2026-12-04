"""Retención de 90 días de las conversaciones del chat, cuenta por cuenta (ADR-030, ADR-024).

Decisión de Borja del 04/12/2026: el texto real del chat se guarda 90 días.
``PurgeExpiredConversations`` borra, con la cuenta fijada (RLS), los mensajes
de más de 90 días y las conversaciones sin mensajes desde entonces; sus
propuestas caen en cascada y sus trazas se quedan sin la conversación. Otra
cuenta no se toca. El plazo sale del ``Clock``.
"""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.use_cases.purge_expired_conversations import (
    CONVERSATION_RETENTION,
    PurgedConversations,
    PurgeExpiredConversations,
)
from kapataz.infrastructure.clock import FrozenClock
from tests.assistant_support import INSERT_MESSAGE, add_agent_rows
from tests.billing_support import SEED_AT, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import run_transaction

pytestmark = [pytest.mark.req("RNF-01"), pytest.mark.req("RN-10")]

NOW = SEED_AT + timedelta(days=200)
OLD = NOW - CONVERSATION_RETENTION - timedelta(days=1)
RECENT = NOW - timedelta(days=10)

_STATE = """
SELECT
    (SELECT count(*) FROM conversations WHERE id = :conversation),
    (SELECT count(*) FROM conversation_messages WHERE conversation_id = :conversation),
    (SELECT count(*) FROM pending_actions WHERE conversation_id = :conversation),
    (SELECT conversation_id IS NULL FROM agent_runs WHERE id = :run)
"""


def _state(database, rows) -> tuple[object, ...]:
    [row] = run_sql(
        database,
        OWNER_ROLE,
        _STATE,
        {"conversation": rows.conversation_id, "run": rows.agent_run_id},
    )
    return tuple(row)


def _add_recent_message(database, tenant_id, rows) -> None:
    """La conversación vieja sigue viva: un mensaje nuevo al final."""
    run_transaction(
        database,
        APP_ROLE,
        [
            (
                INSERT_MESSAGE,
                {
                    "id": uuid4(),
                    "tenant": tenant_id,
                    "conversation": rows.conversation_id,
                    "position": 2,
                    "role": "user",
                    "content": "¿Y el mes pasado?",
                    "run": None,
                    "at": RECENT,
                },
            ),
            (
                "UPDATE conversations SET last_message_at = :at WHERE id = :conversation",
                {"at": RECENT, "conversation": rows.conversation_id},
            ),
        ],
        tenant_id=tenant_id,
    )


def test_borra_lo_viejo_de_cada_cuenta_y_deja_lo_reciente(database, app_factory):
    tenant_a = asyncio.run(create_account(app_factory))
    tenant_b = asyncio.run(create_account(app_factory))
    expired = add_agent_rows(database, tenant_a, at=OLD)
    alive = add_agent_rows(database, tenant_a, at=OLD)
    _add_recent_message(database, tenant_a, alive)
    recent = add_agent_rows(database, tenant_a, at=RECENT)
    other = add_agent_rows(database, tenant_b, at=OLD)
    purge = PurgeExpiredConversations(app_factory, FrozenClock(NOW))

    assert {tenant_a, tenant_b} <= set(asyncio.run(purge.accounts()))
    result = asyncio.run(purge.execute(tenant_a))

    # Dos mensajes viejos de cada una de las dos conversaciones viejas.
    assert result == PurgedConversations(messages=4, conversations=1)
    # La caducada se va con su propuesta; su traza se queda, sin conversación.
    assert _state(database, expired) == (0, 0, 0, True)
    # La que sigue viva pierde los mensajes viejos y conserva el nuevo.
    assert _state(database, alive) == (1, 1, 1, False)
    assert _state(database, recent) == (1, 2, 1, False)
    # La otra cuenta no se toca hasta que le toca su turno.
    assert _state(database, other) == (1, 2, 1, False)

    assert asyncio.run(purge.execute(tenant_b)) == PurgedConversations(2, 1)
    assert _state(database, other) == (0, 0, 0, True)
    # Una segunda vuelta no encuentra nada.
    assert asyncio.run(purge.execute(tenant_a)) == PurgedConversations(0, 0)


def test_el_plazo_sale_del_reloj(database, app_factory):
    tenant = asyncio.run(create_account(app_factory))
    rows = add_agent_rows(database, tenant, at=OLD)
    # Con el reloj justo en el vencimiento, nada ha caducado aún.
    early = PurgeExpiredConversations(app_factory, FrozenClock(OLD + CONVERSATION_RETENTION))

    assert asyncio.run(early.execute(tenant)) == PurgedConversations(0, 0)
    assert _state(database, rows) == (1, 2, 1, False)
