"""POST /api/pending-actions/{id}/confirm y /discard (ADR-018, RN-04, RN-10).

Con el doble en memoria y la app de pruebas. Las propuestas se guardan
directamente en el repositorio, firmadas con la clave de la configuración de
pruebas, para el usuario que ha iniciado sesión.
"""

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.pending_action import PENDING_ACTION_TTL
from tests.pending_action_support import (
    OTHER_SIGNER,
    SIGNER,
    RecordingExecutor,
    executors_with,
    proposal,
    store,
)
from tests.support import harness

pytestmark = pytest.mark.req("RN-04")

EMAIL = "ana@example.com"


def _logged_in(h, email: str = EMAIL) -> tuple[UUID, UUID]:
    h.register_and_verify(email)
    assert h.log_in(email).status_code == 204
    me = h.client.get("/api/auth/me").json()
    return UUID(me["tenant_id"]), UUID(me["user_id"])


def _proposed(h, tenant_id: UUID, user_id: UUID, signer=SIGNER):
    action = proposal(tenant_id, user_id, at=h.clock.now(), signer=signer)
    return asyncio.run(store(h.uow_factory, action))


def test_confirmar_ejecuta_y_devuelve_la_propuesta_ejecutada():
    executor = RecordingExecutor()
    with harness(action_executors=executors_with(executor)) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        response = h.post(f"/api/pending-actions/{action.id}/confirm")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(action.id)
    assert body["conversation_id"] == str(action.conversation_id)
    assert (body["tool"], body["status"]) == ("proponer_cobro", "executed")
    assert body["resolved_at"] == body["executed_at"] is not None
    # Ni el contenido ni la firma salen de la API.
    assert "payload" not in body
    assert "signature" not in body
    assert executor.executed == [action.id]


@pytest.mark.owasp("LLM06")
def test_doble_clic_en_confirmar_ejecuta_una_sola_vez():
    executor = RecordingExecutor()
    with harness(action_executors=executors_with(executor)) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        first = h.post(f"/api/pending-actions/{action.id}/confirm")
        second = h.post(f"/api/pending-actions/{action.id}/confirm")

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert executor.executed == [action.id]


def test_sin_ejecutor_responde_409_con_su_tipo_y_se_puede_descartar():
    # Desde el Bloque 8 todas las escrituras tienen ejecutor: la red sigue ahí.
    with harness(action_executors=PendingActionExecutors()) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        confirm = h.post(f"/api/pending-actions/{action.id}/confirm")
        discard = h.post(f"/api/pending-actions/{action.id}/discard")

    assert confirm.status_code == 409
    assert confirm.headers["content-type"] == "application/problem+json"
    assert confirm.json()["type"] == "/problemas/accion-pendiente-sin-ejecutor"
    assert discard.status_code == 200
    assert discard.json()["status"] == "discarded"


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_otra_cuenta_otro_usuario_o_inexistente_responden_igual_404():
    executor = RecordingExecutor()
    with harness(action_executors=executors_with(executor)) as h:
        tenant_id, user_id = _logged_in(h)
        own = _proposed(h, tenant_id, user_id)
        h.post("/api/auth/logout")
        other_tenant, other_user = _logged_in(h, "luis@example.com")
        foreign = _proposed(h, other_tenant, other_user)
        # La de Ana es de otra cuenta; esta, de otro usuario de la cuenta de Luis.
        colleague = _proposed(h, other_tenant, uuid4())
        responses = [
            h.post(f"/api/pending-actions/{action_id}/{verb}")
            for action_id in (own.id, colleague.id, uuid4())
            for verb in ("confirm", "discard")
        ]
        own_confirm = h.post(f"/api/pending-actions/{foreign.id}/confirm")

    bodies = {(r.status_code, r.headers["content-type"], r.text) for r in responses}
    assert len(bodies) == 1
    [(status, content_type, _)] = bodies
    assert (status, content_type) == (404, "application/problem+json")
    assert responses[0].json() == {
        "type": "/problemas/accion-pendiente-no-encontrada",
        "title": "La propuesta no existe.",
        "status": 404,
    }
    assert own_confirm.status_code == 200
    assert executor.executed == [foreign.id]


@pytest.mark.owasp("A04")
def test_firma_que_no_cuadra_responde_409_rechazada():
    executor = RecordingExecutor()
    with harness(action_executors=executors_with(executor)) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id, signer=OTHER_SIGNER)
        response = h.post(f"/api/pending-actions/{action.id}/confirm")

    assert response.status_code == 409
    assert response.json()["type"] == "/problemas/accion-pendiente-rechazada"
    assert executor.executed == []


def test_caducada_responde_409_caducada():
    executor = RecordingExecutor()
    with harness(action_executors=executors_with(executor)) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        h.clock.advance(PENDING_ACTION_TTL + timedelta(seconds=1))
        confirm = h.post(f"/api/pending-actions/{action.id}/confirm")
        discard = h.post(f"/api/pending-actions/{action.id}/discard")

    for response in (confirm, discard):
        assert response.status_code == 409
        assert response.json()["type"] == "/problemas/accion-pendiente-caducada"
    assert executor.executed == []


def test_descartar_tras_confirmar_responde_409():
    with harness(action_executors=executors_with(RecordingExecutor())) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        h.post(f"/api/pending-actions/{action.id}/confirm")
        response = h.post(f"/api/pending-actions/{action.id}/discard")

    assert response.status_code == 409
    assert response.json()["type"] == "/problemas/cambio-de-estado-de-accion-pendiente-no-permitido"


@pytest.mark.owasp("A01")
@pytest.mark.parametrize("verb", ["confirm", "discard"])
def test_sin_csrf_se_rechaza_y_no_cambia_nada(verb):
    executor = RecordingExecutor()
    with harness(action_executors=executors_with(executor)) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        response = h.client.post(f"/api/pending-actions/{action.id}/{verb}")
        again = h.post(f"/api/pending-actions/{action.id}/discard")

    assert response.status_code == 403
    assert response.json()["type"] == "/problemas/csrf-no-valido"
    assert executor.executed == []
    assert again.json()["status"] == "discarded"


@pytest.mark.owasp("A01")
@pytest.mark.parametrize("verb", ["confirm", "discard"])
def test_sin_sesion_responde_401(verb):
    with harness() as h:
        response = h.post(f"/api/pending-actions/{uuid4()}/{verb}")

    assert response.status_code == 401
    assert response.json()["type"] == "/problemas/no-autenticado"


@pytest.mark.parametrize("verb", ["confirm", "discard"])
def test_un_id_que_no_es_uuid_responde_422(verb):
    with harness() as h:
        _logged_in(h)
        response = h.post(f"/api/pending-actions/no-es-un-uuid/{verb}")

    assert response.status_code == 422
    assert response.json()["type"] == "/problemas/datos-no-validos"


@pytest.mark.req("RN-12")
def test_confirmar_sin_suscripcion_activa_responde_403():
    with harness(action_executors=executors_with(RecordingExecutor())) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        h.subscriptions.deactivate(TenantId(tenant_id))
        response = h.post(f"/api/pending-actions/{action.id}/confirm")

    assert response.status_code == 403
    assert response.json()["type"] == "/problemas/suscripcion-inactiva"


def test_leer_una_propuesta_da_su_estado_y_lo_que_creo():
    with harness(action_executors=executors_with(RecordingExecutor())) as h:
        tenant_id, user_id = _logged_in(h)
        action = _proposed(h, tenant_id, user_id)
        before = h.client.get(f"/api/pending-actions/{action.id}")
        h.post(f"/api/pending-actions/{action.id}/confirm")
        after = h.client.get(f"/api/pending-actions/{action.id}")

    assert before.status_code == 200, before.text
    assert (before.json()["status"], before.json()["result"]) == ("pending", None)
    assert after.json()["status"] == "executed"
    # El ejecutor falso informa de un cobro con el id de la propia propuesta.
    assert after.json()["result"] == {
        "kind": "payment",
        "id": str(action.id),
        "number": None,
        "exists": True,
        # Su carga no es la de un cobro de verdad: no se sabe de qué factura es.
        "invoice_id": None,
    }


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_leer_una_propuesta_de_otra_cuenta_o_de_otro_usuario_responde_404():
    with harness() as h:
        tenant_id, user_id = _logged_in(h)
        own = _proposed(h, tenant_id, user_id)
        h.post("/api/auth/logout")
        other_tenant, _ = _logged_in(h, "luis@example.com")
        colleague = _proposed(h, other_tenant, uuid4())
        responses = [
            h.client.get(f"/api/pending-actions/{action_id}")
            for action_id in (own.id, colleague.id, uuid4())
        ]

    assert {(r.status_code, r.text) for r in responses} == {
        (404, responses[0].text),
    }
    assert responses[0].json()["type"] == "/problemas/accion-pendiente-no-encontrada"
