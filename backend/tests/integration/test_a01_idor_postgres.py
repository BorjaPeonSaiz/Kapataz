"""Las rutas de la API con recursos de otra cuenta, con PostgreSQL y RLS (RN-10, T-01, ADR-024).

El recorrido es el de ``tests/security/test_a01_idor_todas_las_rutas.py``: allí
responde el doble en memoria y aquí la base de datos, con el rol de la app.
"""

import asyncio
from uuid import UUID, uuid4

import pytest

from kapataz.infrastructure.persistence.agent_store import PostgresAgentStore
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.assistant_support import INSERT_CONVERSATION
from tests.idor_support import (
    assert_foreign_ids_do_not_exist,
    assert_owner_finds_them,
    create_resources,
)
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.sql_support import run_transaction
from tests.pending_action_support import RecordingExecutor, executors_with, proposal, store
from tests.support import Harness, harness

OWNER, STRANGER = "idor-pg-ana@example.com", "idor-pg-luis@example.com"


@pytest.mark.req("RN-10")
@pytest.mark.req("RNF-13")
@pytest.mark.owasp("A01")
def test_a01_idor_con_postgres(database):
    executor = RecordingExecutor()

    def add_proposal(h: Harness) -> UUID:
        me = h.client.get("/api/auth/me").json()
        tenant_id, user_id = UUID(me["tenant_id"]), UUID(me["user_id"])
        conversation_id = uuid4()
        ids = {"id": conversation_id, "tenant": tenant_id, "user": user_id, "at": h.clock.now()}
        run_transaction(database, APP_ROLE, [(INSERT_CONVERSATION, ids)], tenant_id=tenant_id)
        action = proposal(tenant_id, user_id, at=h.clock.now(), conversation_id=conversation_id)
        return asyncio.run(store(h.uow_factory, action)).id

    engine = database.engine(APP_ROLE)
    with harness(
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine),
        database_probe=SqlDatabaseProbe(engine),
        action_executors=executors_with(executor),
        agent_store=PostgresAgentStore(engine),
    ) as h:
        resources = create_resources(h, OWNER, add_proposal)
        assert_foreign_ids_do_not_exist(h, resources, STRANGER)
        assert executor.executed == []
        assert_owner_finds_them(h, resources, OWNER)
