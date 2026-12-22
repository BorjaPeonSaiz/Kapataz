"""Tarea periódica de retención de las conversaciones, sin PostgreSQL (ADR-026, ADR-030).

Recorre las cuentas una a una con la cuenta fijada en cada transacción; el
fallo de una no para a las demás y los logs solo llevan identificadores y
números. El borrado de verdad se prueba en
``tests/integration/persistence/test_retencion_conversaciones.py``.
"""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from kapataz.application.use_cases.purge_expired_conversations import (
    CONVERSATION_RETENTION,
    PurgeExpiredConversations,
)
from kapataz.domain.accounts.model import TenantId, User, UserId, demo_tenant_id
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.queue.worker_app import (
    PURGE_CONVERSATIONS_CRON,
    PURGE_CONVERSATIONS_TASK,
    RETENTION_CONTEXT_KEY,
    build_procrastinate_app,
    purge_conversations_task,
)
from tests.billing_support import SEED_AT
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = [pytest.mark.req("RNF-01"), pytest.mark.req("RN-10")]


@dataclass
class FakeJob:
    id: int = 7
    attempts: int = 0


@dataclass
class FakeContext:
    job: FakeJob
    additional_context: dict[str, Any] = field(default_factory=dict)


def _with_users(factory: MemoryUnitOfWorkFactory, count: int) -> list[TenantId]:
    tenants = sorted(TenantId(uuid4()) for _ in range(count))
    for tenant in tenants:
        user_id = UserId(uuid4())
        factory.state.users[user_id] = User(
            id=user_id,
            tenant_id=tenant,
            email=f"{user_id.hex}@example.com",
            password_hash="x",
            email_verified_at=SEED_AT,
            created_at=SEED_AT,
        )
    return tenants


def _run(purge: PurgeExpiredConversations | None) -> None:
    context = FakeContext(FakeJob(), {RETENTION_CONTEXT_KEY: purge})
    asyncio.run(purge_conversations_task(context, timestamp=0))  # type: ignore[arg-type]


def test_recorre_cada_cuenta_con_su_cuenta_fijada_y_el_plazo_del_reloj(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    first, second = _with_users(factory, 2)
    retention = factory.conversation_retention
    retention.messages = {first: 3}
    retention.conversations = {first: 1}
    now = SEED_AT + timedelta(days=365)

    _run(PurgeExpiredConversations(factory, FrozenClock(now)))

    cutoff = now - CONVERSATION_RETENTION
    assert retention.calls == [
        (what, tenant, cutoff)
        # En la demostración conversa el usuario de la cuenta: se purga igual.
        for tenant in (first, demo_tenant_id(first), second, demo_tenant_id(second))
        for what in ("messages", "conversations")
    ]
    lines = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert [line["event"] for line in lines] == ["retencion_cuenta", "retencion_terminada"]
    assert lines[0]["tenant_id"] == str(first)
    assert (lines[0]["mensajes"], lines[0]["conversaciones"]) == (3, 1)
    assert lines[1]["fallidas"] == 0


@pytest.mark.req("RNF-08")
def test_el_fallo_de_una_cuenta_no_para_a_las_demas(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    failing, healthy = _with_users(factory, 2)
    retention = factory.conversation_retention
    retention.failing = {failing}
    retention.messages = {healthy: 1}

    _run(PurgeExpiredConversations(factory, FrozenClock(SEED_AT)))

    assert [call[1] for call in retention.calls if call[1] == healthy] == [healthy, healthy]
    lines = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    error = next(line for line in lines if line["event"] == "retencion_error")
    # Solo el tipo: el mensaje de un error podría llevar datos.
    assert (error["tenant_id"], error["error_type"]) == (str(failing), "RuntimeError")
    assert "fallo guionizado" not in captured_logs.getvalue()
    assert lines[-1]["fallidas"] == 1


def test_sin_configurar_no_hace_nada(captured_logs):
    _run(None)

    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert line["event"] == "retencion_sin_configurar"


def test_es_periodica_diaria_en_la_cola_de_mantenimiento():
    app = build_procrastinate_app("postgresql://kapataz_app:x@localhost/kapataz")
    task = app.tasks[PURGE_CONVERSATIONS_TASK]

    assert task.queue == "mantenimiento"
    # Un solo lote en cola a la vez, aunque el worker se retrase.
    assert task.queueing_lock == PURGE_CONVERSATIONS_TASK
    periodic = {p.periodic_id: p for p in app.periodic_registry.periodic_tasks.values()}
    assert periodic["retencion-conversaciones"].cron == PURGE_CONVERSATIONS_CRON
    assert PURGE_CONVERSATIONS_CRON == "17 3 * * *"
