"""/api/conversations: listar, reabrir y borrar (``docs/11`` §13.1, K21)."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from kapataz.api.schemas.cursor import encode_cursor
from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.llm.fake_llm import FakeLlm
from tests.demo_support import enter_demo
from tests.idor_support import add_conversation, switch_space
from tests.support import harness

pytestmark = pytest.mark.req("RF-CO-01")

EMAIL = "ana@example.com"
NOT_FOUND = "/problemas/conversacion-no-encontrada"


def _logged_in(h) -> TenantId:
    h.register_and_verify(EMAIL)
    assert h.log_in(EMAIL).status_code == 204
    return TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))


def test_se_lista_se_reabre_y_se_sigue():
    with harness(llm=FakeLlm("Nada pendiente.")) as h:
        _logged_in(h)
        assert h.post("/api/chat", {"message": "¿Quién\n me  debe?"}).status_code == 200
        [listed] = h.client.get("/api/conversations").json()["items"]
        opened = h.client.get(f"/api/conversations/{listed['id']}")
        again = h.post("/api/chat", {"message": "¿Y ahora?", "conversation_id": listed["id"]})
        after = h.client.get(f"/api/conversations/{listed['id']}").json()

    assert listed["title"] == "¿Quién me debe?"
    assert opened.json() == {
        "id": listed["id"],
        "messages": [
            {
                "role": "user",
                "text": "¿Quién\n me  debe?",
                "proposal_id": None,
                "had_detail": False,
            },
            {
                "role": "assistant",
                "text": "Nada pendiente.",
                "proposal_id": None,
                "had_detail": False,
            },
        ],
        "truncated": False,
    }
    assert opened.headers["cache-control"] == "no-store"
    assert again.status_code == 200
    assert len(after["messages"]) == 4


def test_se_pagina_y_un_cursor_malo_es_un_422():
    with harness() as h:
        _logged_in(h)
        ids = []
        for n in range(3):
            ids.append(str(add_conversation(h, f"Pregunta {n}")))
            h.clock.advance(timedelta(minutes=1))
        first = h.client.get("/api/conversations?limit=2").json()
        second = h.client.get(
            "/api/conversations", params={"limit": 2, "cursor": first["next_cursor"]}
        ).json()
        # Un instante que no cabe en UTC desbordaba en la base de datos.
        extreme = encode_cursor("0001-01-01T00:00:00+14:00", ids[0])
        bad = [
            h.client.get("/api/conversations", params={"cursor": cursor})
            for cursor in ("nada", extreme)
        ]

    assert [item["id"] for item in (*first["items"], *second["items"])] == ids[::-1]
    assert second["next_cursor"] is None
    for response in bad:
        assert (response.status_code, response.json()["type"]) == (
            422,
            "/problemas/cursor-no-valido",
        )


def test_un_primer_mensaje_largo_se_corta_en_el_titulo():
    with harness() as h:
        _logged_in(h)
        add_conversation(h, "palabra " * 400)
        [listed] = h.client.get("/api/conversations").json()["items"]

    assert len(listed["title"]) <= 120
    assert listed["title"].endswith("palabra…")


@pytest.mark.req("RN-12")
def test_se_borra_tambien_sin_suscripcion():
    with harness() as h:
        tenant_id = _logged_in(h)
        path = f"/api/conversations/{add_conversation(h)}"
        h.subscriptions.deactivate(tenant_id)
        assert h.client.get(path).status_code == 200
        assert h.delete(path).status_code == 204
        gone = h.client.get(path)
        twice = h.delete(path)
        chat = h.client.get("/api/conversations").json()["items"]

    assert (gone.status_code, gone.json()["type"]) == (404, NOT_FOUND)
    assert twice.status_code == 404
    assert chat == []


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_a01_la_cuenta_y_su_demostracion_no_comparten_conversaciones():
    with harness() as h:
        tenant_id = _logged_in(h)
        path = f"/api/conversations/{add_conversation(h)}"
        enter_demo(h, tenant_id)
        assert h.client.get("/api/conversations").json()["items"] == []
        assert h.client.get(path).status_code == 404
        assert h.delete(path).status_code == 404
        switch_space(h, "own")
        assert h.client.get(path).status_code == 200


@pytest.mark.owasp("A01")
def test_a01_borrar_exige_el_token_csrf():
    with harness() as h:
        _logged_in(h)
        assert h.client.delete(f"/api/conversations/{uuid4()}").status_code == 403
