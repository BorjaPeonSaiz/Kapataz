"""Ninguna ruta de la API deja llegar a los datos de otra cuenta (RN-10, T-01, ADR-024).

La lista de rutas es la de ``docs/api/openapi.json``, que una prueba de contrato
mantiene igual que la app. Con PostgreSQL y RLS, en
``tests/integration/test_a01_idor_postgres.py``.
"""

import asyncio
import re
from uuid import UUID, uuid4

import pytest

from tests.idor_support import (
    PUBLIC,
    assert_foreign_ids_do_not_exist,
    assert_owner_finds_them,
    create_resources,
    operations,
)
from tests.pending_action_support import RecordingExecutor, executors_with, proposal, store
from tests.support import Harness, harness

pytestmark = [pytest.mark.req("RN-10"), pytest.mark.owasp("A01")]

OWNER, STRANGER = "idor-ana@example.com", "idor-luis@example.com"


def _add_proposal(h: Harness) -> UUID:
    me = h.client.get("/api/auth/me").json()
    action = proposal(UUID(me["tenant_id"]), UUID(me["user_id"]), at=h.clock.now())
    return asyncio.run(store(h.uow_factory, action)).id


def test_a01_idor_todas_las_rutas():
    executor = RecordingExecutor()
    with harness(action_executors=executors_with(executor)) as h:
        resources = create_resources(h, OWNER, _add_proposal)
        assert_foreign_ids_do_not_exist(h, resources, STRANGER)
        assert executor.executed == []
        assert_owner_finds_them(h, resources, OWNER)


@pytest.mark.req("RF-AC-01")
@pytest.mark.parametrize(
    "operation",
    [operation for operation in operations() if operation not in PUBLIC],
    ids=" ".join,
)
def test_sin_sesion_ninguna_ruta_privada_responde(operation):
    method, path = operation
    with harness() as h:
        # El token CSRF sin sesión es válido: lo que falta es la sesión.
        response = h.client.request(
            method.upper(), re.sub(r"\{\w+\}", str(uuid4()), path), headers=h.write_headers()
        )

    assert response.status_code == 401, response.text
    assert response.json()["type"] == "/problemas/no-autenticado"


def test_las_rutas_publicas_existen():
    """Una que se quita del contrato no se queda en la lista de permitidas."""
    assert set(operations()) >= PUBLIC
