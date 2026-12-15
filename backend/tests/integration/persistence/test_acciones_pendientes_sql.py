"""Confirmar y descartar propuestas contra PostgreSQL, con el rol de la app (ADR-018, ADR-024).

El repositorio (``SqlPendingActionRepository``) y los casos de uso sobre la
tabla de la migración 0017: RLS, bloqueo de la fila, el trigger de las
transiciones (``KZR04``) y una sola ejecución con dos confirmaciones a la vez.
"""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kapataz.application.errors import PendingActionRuleError
from kapataz.application.use_cases.pending_actions.common import PendingActionNotFoundError
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.application.use_cases.pending_actions.discard_pending_action import (
    DiscardPendingAction,
)
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId
from kapataz.domain.assistant.errors import PendingActionExpiredError
from kapataz.domain.assistant.pending_action import (
    PENDING_ACTION_TTL,
    ExecutionResult,
    ExecutionResultKind,
    PendingActionStatus,
)
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.assistant_support import add_agent_rows
from tests.billing_support import SEED_AT, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.pending_action_support import (
    SIGNER,
    RecordingExecutor,
    executors_with,
    proposal,
    store,
    stored,
)

pytestmark = pytest.mark.req("RN-04")


@pytest.fixture
def owner(app_factory, database):
    """Una cuenta con un usuario y su conversación, y una propuesta suya guardada."""
    tenant_id = asyncio.run(create_account(app_factory))
    rows = add_agent_rows(database, tenant_id)
    user = AuthenticatedUser(
        user_id=rows.user_id,
        tenant_id=tenant_id,
        email="propuestas@example.com",
        session_id=SessionId(uuid4()),
    )
    action = proposal(tenant_id, rows.user_id, at=SEED_AT, conversation_id=rows.conversation_id)
    asyncio.run(store(app_factory, action))
    return user, action


def _confirm(factory, executor, clock):
    return ConfirmPendingAction(
        factory, clock, SIGNER, executors_with(executor), FakeSubscriptions()
    )


def test_el_repositorio_devuelve_la_propuesta_tal_como_se_firmo(app_factory, owner):
    _, action = owner

    assert asyncio.run(stored(app_factory, action)) == action


def test_confirmar_deja_la_fila_ejecutada_pasando_por_confirmada(app_factory, database, owner):
    user, action = owner
    executor = RecordingExecutor()
    clock = FrozenClock(SEED_AT + timedelta(minutes=2))

    result = asyncio.run(_confirm(app_factory, executor, clock).execute(user, action.id))

    assert result.status is PendingActionStatus.EXECUTED
    [row] = run_sql(
        database,
        APP_ROLE,
        "SELECT status, resolved_at, executed_at, result_kind, result_id "
        "FROM pending_actions WHERE id = :id",
        {"id": action.id},
        tenant_id=user.tenant_id,
    )
    # Lo que creó el ejecutor queda en la fila (migración 0019, ADR-035).
    assert tuple(row) == ("executed", clock.now(), clock.now(), "payment", action.id)
    assert executor.executed == [action.id]
    assert asyncio.run(stored(app_factory, action)) == result
    assert result.result == ExecutionResult(ExecutionResultKind.PAYMENT, action.id)

    # Y no cambia después: KZR04 solo deja escribirlo al pasar a ejecutada.
    with pytest.raises(DBAPIError, match="RN-04"):
        run_sql(
            database,
            APP_ROLE,
            "UPDATE pending_actions SET result_id = gen_random_uuid() WHERE id = :id",
            {"id": action.id},
            tenant_id=user.tenant_id,
        )


def test_el_resultado_no_se_escribe_sin_ejecutar(database, owner):
    user, action = owner

    # Pendiente, con resultado: el trigger (KZR04) solo lo deja al ejecutar.
    with pytest.raises(DBAPIError, match="RN-04: el resultado"):
        run_sql(
            database,
            APP_ROLE,
            "UPDATE pending_actions SET result_kind = 'payment', result_id = id WHERE id = :id",
            {"id": action.id},
            tenant_id=user.tenant_id,
        )
    run_sql(
        database,
        APP_ROLE,
        "UPDATE pending_actions SET status = 'confirmed', resolved_at = created_at WHERE id = :id",
        {"id": action.id},
        tenant_id=user.tenant_id,
    )
    # Ejecutada con el resultado de otra herramienta (un cobro no crea un presupuesto).
    with pytest.raises(DBAPIError, match="ck_pending_actions_result_of_tool"):
        run_sql(
            database,
            APP_ROLE,
            "UPDATE pending_actions SET status = 'executed', executed_at = created_at, "
            "result_kind = 'quote', result_id = id WHERE id = :id",
            {"id": action.id},
            tenant_id=user.tenant_id,
        )


@pytest.mark.owasp("LLM06")
def test_dos_confirmaciones_a_la_vez_ejecutan_una_sola_vez(app_factory, owner):
    user, action = owner

    class SlowExecutor(RecordingExecutor):
        async def execute(self, uow, pending):
            result = await super().execute(uow, pending)
            # La primera retiene el bloqueo: la segunda espera en FOR UPDATE.
            await asyncio.sleep(0.3)
            return result

    executor = SlowExecutor()
    use_case = _confirm(app_factory, executor, FrozenClock(SEED_AT + timedelta(minutes=1)))

    async def both():
        return await asyncio.gather(
            use_case.execute(user, action.id), use_case.execute(user, action.id)
        )

    first, second = asyncio.run(both())

    assert executor.executed == [action.id]
    assert first == second
    assert first.status is PendingActionStatus.EXECUTED


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_propuesta_de_otra_cuenta_no_existe_con_rls(app_factory, owner):
    user, action = owner
    other_tenant = asyncio.run(create_account(app_factory))
    intruder = replace(user, tenant_id=other_tenant)
    executor = RecordingExecutor()

    with pytest.raises(PendingActionNotFoundError):
        asyncio.run(
            _confirm(app_factory, executor, FrozenClock(SEED_AT)).execute(intruder, action.id)
        )
    with pytest.raises(PendingActionNotFoundError):
        asyncio.run(
            DiscardPendingAction(app_factory, FrozenClock(SEED_AT)).execute(intruder, action.id)
        )

    assert asyncio.run(stored(app_factory, action)).status is PendingActionStatus.PENDING
    assert executor.executed == []


def test_caducada_queda_guardada_como_caducada(app_factory, owner):
    user, action = owner
    clock = FrozenClock(SEED_AT + PENDING_ACTION_TTL)

    with pytest.raises(PendingActionExpiredError):
        asyncio.run(DiscardPendingAction(app_factory, clock).execute(user, action.id))

    expired = asyncio.run(stored(app_factory, action))
    assert (expired.status, expired.resolved_at) == (PendingActionStatus.EXPIRED, clock.now())


def test_descartar_queda_guardado(app_factory, owner):
    user, action = owner
    clock = FrozenClock(SEED_AT + timedelta(minutes=10))

    asyncio.run(DiscardPendingAction(app_factory, clock).execute(user, action.id))

    assert asyncio.run(stored(app_factory, action)).status is PendingActionStatus.DISCARDED


@pytest.mark.owasp("A04")
def test_el_trigger_de_las_transiciones_sale_como_error_de_la_aplicacion(app_factory, owner):
    """De pendiente a ejecutada sin pasar por confirmada: KZR04 llega con su slug."""
    _, action = owner
    at = SEED_AT + timedelta(minutes=1)
    skipped = replace(action, status=PendingActionStatus.EXECUTED, resolved_at=at, executed_at=at)

    async def save() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(action.tenant_id)
            await uow.pending_actions.save(skipped)
            await uow.commit()

    with pytest.raises(PendingActionRuleError) as caught:
        asyncio.run(save())

    assert caught.value.slug == "cambio-de-estado-de-accion-pendiente-no-permitido"


_POPULATE = (
    "WITH accounts AS ("
    "  INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
    "  SELECT gen_random_uuid(), NULL, 'standard', NULL, now() FROM generate_series(1, 40) "
    "  RETURNING id), "
    "people AS ("
    "  INSERT INTO users (id, tenant_id, email, password_hash, email_verified_at, created_at) "
    "  SELECT gen_random_uuid(), id, md5(id::text) || '@example.com', 'hash', NULL, now() "
    "  FROM accounts RETURNING id, tenant_id), "
    "chats AS ("
    "  INSERT INTO conversations (id, tenant_id, user_id, created_at, last_message_at) "
    "  SELECT gen_random_uuid(), tenant_id, id, now(), now() FROM people "
    "  RETURNING id, tenant_id, user_id) "
    "INSERT INTO pending_actions (id, tenant_id, user_id, conversation_id, tool, payload, "
    "content_hash, signature, status, created_at, expires_at) "
    "SELECT gen_random_uuid(), c.tenant_id, c.user_id, c.id, 'proponer_cobro', p.payload, "
    "encode(sha256(convert_to(p.payload, 'UTF8')), 'hex'), repeat('a', 64), 'pending', "
    "now(), now() + interval '30 minutes' "
    "FROM chats c CROSS JOIN generate_series(1, 100) g "
    "CROSS JOIN LATERAL (SELECT '{\"n\":' || g || '}' AS payload) p"
)


def test_la_propuesta_se_busca_por_la_clave_primaria(database):
    """EXPLAIN con 4000 propuestas en 40 cuentas, en una transacción que se deshace."""

    async def plan() -> str:
        engine = database.engine(OWNER_ROLE)
        try:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                try:
                    await conn.execute(text(_POPULATE))
                    await conn.execute(text("ANALYZE pending_actions"))
                    tenant_id, action_id = (
                        await conn.execute(
                            text("SELECT tenant_id, id FROM pending_actions LIMIT 1")
                        )
                    ).one()
                    # La consulta de ``get_for_update``: la cuenta (que RLS repite) y el id.
                    explained = await conn.execute(
                        text(
                            "EXPLAIN (FORMAT JSON) SELECT * FROM pending_actions "
                            "WHERE tenant_id = :t AND id = :id FOR UPDATE"
                        ),
                        {"t": tenant_id, "id": action_id},
                    )
                    return json.dumps(explained.scalar_one())
                finally:
                    await transaction.rollback()
        finally:
            await engine.dispose()

    explained = asyncio.run(plan())
    assert "Seq Scan" not in explained, explained
    assert "pk_pending_actions" in explained, explained
