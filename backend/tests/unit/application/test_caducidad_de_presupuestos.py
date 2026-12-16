"""Caducidad diaria de los presupuestos enviados, sin PostgreSQL (RF-PR-04, ADR-034, ADR-035).

El caso de uso recorre las cuentas con usuarios, cada una en su transacción, y
deja el evento ``quote_expired`` con el actor ``system``. La tarea periódica
del worker no para si falla una cuenta y solo registra identificadores y
números. Con PostgreSQL, ``expirable`` y su índice se prueban en
``tests/integration/persistence/test_presupuestos_sql.py``.
"""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from kapataz.application.use_cases.quotes.expire_quotes import ExpireQuotes
from kapataz.domain.accounts.model import TenantId, User, UserId
from kapataz.domain.audit.model import AuditActor, AuditEventType
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.queue.worker_app import (
    EXPIRE_QUOTES_CRON,
    EXPIRE_QUOTES_TASK,
    EXPIRY_CONTEXT_KEY,
    build_procrastinate_app,
    expire_quotes_task,
)
from tests.billing_support import SEED_AT, create_account
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.quote_support import add_named_customer, add_quote

pytestmark = pytest.mark.req("RF-PR-04")

# Enviado el 18/11/2026 con 30 días: válido hasta el 18/12/2026 (día de España).
LAST_VALID_DAY = SEED_AT + timedelta(days=30)
DAY_AFTER = SEED_AT + timedelta(days=31)


@dataclass
class FakeJob:
    id: int = 11
    attempts: int = 0


@dataclass
class FakeContext:
    job: FakeJob
    additional_context: dict[str, Any] = field(default_factory=dict)


def _account_with_user(factory: MemoryUnitOfWorkFactory) -> TenantId:
    tenant_id = asyncio.run(create_account(factory))
    user_id = UserId(uuid4())
    factory.state.users[user_id] = User(
        id=user_id,
        tenant_id=tenant_id,
        email=f"{user_id.hex}@example.com",
        password_hash="x",
        email_verified_at=SEED_AT,
        created_at=SEED_AT,
    )
    return tenant_id


def _sent_quote(factory: MemoryUnitOfWorkFactory, tenant_id: TenantId, sequence: int = 1):
    customer_id = asyncio.run(add_named_customer(factory, tenant_id, "Comunidad Río Ebro"))
    return asyncio.run(
        add_quote(factory, tenant_id, customer_id, sequence=sequence, sent_at=SEED_AT)
    )


def test_caduca_el_dia_siguiente_al_ultimo_de_validez_con_actor_system():
    factory = MemoryUnitOfWorkFactory()
    tenant_id = _account_with_user(factory)
    quote = _sent_quote(factory, tenant_id)

    on_last_day = asyncio.run(ExpireQuotes(factory, FrozenClock(LAST_VALID_DAY)).execute(tenant_id))
    after = asyncio.run(ExpireQuotes(factory, FrozenClock(DAY_AFTER)).execute(tenant_id))
    again = asyncio.run(ExpireQuotes(factory, FrozenClock(DAY_AFTER)).execute(tenant_id))

    assert (on_last_day, after, again) == (0, 1, 0)
    stored = factory.state.quotes[quote.id]
    assert stored.status is QuoteStatus.EXPIRED
    [event] = [e for e in factory.state.audit_events.values() if e.subject_id == quote.id]
    assert (event.event_type, event.actor, event.user_id) == (
        AuditEventType.QUOTE_EXPIRED,
        AuditActor.SYSTEM,
        None,
    )
    assert event.occurred_at == DAY_AFTER
    assert dict(event.details) == {"version": 1}


@pytest.mark.req("RN-10")
def test_solo_recorre_las_cuentas_con_usuarios():
    factory = MemoryUnitOfWorkFactory()
    with_user = _account_with_user(factory)
    without_user = asyncio.run(create_account(factory))

    accounts = asyncio.run(ExpireQuotes(factory, FrozenClock(DAY_AFTER)).accounts())

    assert with_user in accounts
    assert without_user not in accounts


def _run(expire: ExpireQuotes | None) -> None:
    context = FakeContext(FakeJob(), {EXPIRY_CONTEXT_KEY: expire})
    asyncio.run(expire_quotes_task(context, timestamp=0))  # type: ignore[arg-type]


def test_la_tarea_caduca_cuenta_por_cuenta_y_solo_registra_numeros(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    first = _account_with_user(factory)
    second = _account_with_user(factory)
    _sent_quote(factory, first)

    _run(ExpireQuotes(factory, FrozenClock(DAY_AFTER)))

    lines = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert [line["event"] for line in lines] == ["caducidad_cuenta", "caducidad_terminada"]
    assert (lines[0]["tenant_id"], lines[0]["caducados"]) == (str(first), 1)
    assert lines[1]["fallidas"] == 0
    assert str(second) not in captured_logs.getvalue()
    assert "Río Ebro" not in captured_logs.getvalue()


class _FailingExpire(ExpireQuotes):
    def __init__(self, factory: MemoryUnitOfWorkFactory, failing: TenantId) -> None:
        super().__init__(factory, FrozenClock(DAY_AFTER))
        self._failing = failing

    async def execute(self, tenant_id: TenantId) -> int:
        if tenant_id == self._failing:
            msg = "fallo guionizado con Río Ebro"
            raise RuntimeError(msg)
        return await super().execute(tenant_id)


@pytest.mark.req("RNF-08")
def test_el_fallo_de_una_cuenta_no_para_a_las_demas(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    failing = _account_with_user(factory)
    healthy = _account_with_user(factory)
    quote = _sent_quote(factory, healthy)

    _run(_FailingExpire(factory, failing))

    assert factory.state.quotes[quote.id].status is QuoteStatus.EXPIRED
    lines = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    error = next(line for line in lines if line["event"] == "caducidad_error")
    # Solo el tipo: el mensaje de un error podría llevar datos.
    assert (error["tenant_id"], error["error_type"]) == (str(failing), "RuntimeError")
    assert "Río Ebro" not in captured_logs.getvalue()
    assert lines[-1]["fallidas"] == 1


def test_sin_configurar_no_hace_nada(captured_logs):
    _run(None)

    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert line["event"] == "caducidad_sin_configurar"


def test_es_periodica_diaria_en_la_cola_de_mantenimiento():
    app = build_procrastinate_app("postgresql://kapataz_app:x@localhost/kapataz")
    task = app.tasks[EXPIRE_QUOTES_TASK]

    assert task.queue == "mantenimiento"
    assert task.queueing_lock == EXPIRE_QUOTES_TASK
    periodic = {p.periodic_id: p for p in app.periodic_registry.periodic_tasks.values()}
    assert periodic["caducidad-presupuestos"].cron == EXPIRE_QUOTES_CRON
    # Pasada la medianoche de España en invierno y en verano (23:07 UTC es 00:07 o 01:07).
    assert EXPIRE_QUOTES_CRON == "7 23 * * *"
