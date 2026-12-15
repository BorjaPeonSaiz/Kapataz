"""Presupuesto pedido en el chat, de punta a punta por la API (RF-PR-01 a 03, D5, P10).

Con ``FakeLlm`` guionizado y el doble en memoria: el modelo busca al cliente y
pide la propuesta; la API emite la tarjeta (evento ``proposal``) y solo
Confirmar crea el borrador. Los datos son sintéticos (ADR-020).
"""

import asyncio
import json
from typing import Any
from uuid import UUID

import pytest

from kapataz.api.schemas.pending_actions import PendingActionOut
from kapataz.application.ports.billing_queries import CustomerMatch
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.pending_action import MAX_DECISIONS_PER_MINUTE
from kapataz.infrastructure.llm.fake_llm import FakeLlm, FakeReply, FakeToolCall
from tests.proposal_support import (
    CUSTOMER_NAME,
    TWELVE_PRICES,
    with_price_history,
)
from tests.quote_support import add_named_customer
from tests.support import START, harness, parse_sse

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.req("RF-PR-03")]

EMAIL = "ana@example.com"
ASKED = "presupuesto para Ana Gil, tres puntos de luz"


def _script(times: int = 1) -> FakeLlm:
    turn = [
        FakeReply(text="", tool_calls=(FakeToolCall("buscar_clientes", {"texto": "Ana Gil"}),)),
        FakeReply(
            text="",
            tool_calls=(
                FakeToolCall(
                    "proponer_presupuesto",
                    {
                        "cliente_id": "c1",
                        "lineas": [{"concepto": "Punto de luz", "cantidad": "3", "unidad": "ud"}],
                    },
                ),
            ),
        ),
        FakeReply(text="Te dejo la propuesta para que la revises."),
    ]
    return FakeLlm(script=turn * times)


def _scene(h) -> None:
    """Dado que el concepto aparece en 12 facturas con mediana 45,00 € y hay una Ana Gil."""
    h.register_and_verify(EMAIL)
    assert h.log_in(EMAIL).status_code == 204
    tenant = TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))
    with_price_history(h.memory_uow, *TWELVE_PRICES, today=START.date())
    customer_id = asyncio.run(add_named_customer(h.uow_factory, tenant, CUSTOMER_NAME))
    h.memory_uow.billing_queries.customers = (CustomerMatch(id=customer_id, name=CUSTOMER_NAME),)


def _proposal(h) -> dict[str, Any]:
    events = parse_sse(h.post("/api/chat", {"message": ASKED}).text)
    [data] = [data for name, data in events if name == "proposal"]
    return json.loads(data)


@pytest.mark.req("RF-PR-01")
@pytest.mark.req("RF-PR-02")
@pytest.mark.req("RN-06")
def test_escenario_presupuesto_por_voz_con_precios_del_historico():
    """docs/01 §5. El dictado es del Bloque 9: aquí entra ya como texto."""
    with harness(llm=_script()) as h:
        _scene(h)

        # Cuando dicto «presupuesto para Ana Gil, tres puntos de luz»
        action = _proposal(h)

        # Entonces se propone un borrador con una línea de 3 × 45,00 €
        quote = action["quote"]
        [line] = quote["lines"]
        assert (line["quantity"], line["unit_price"], line["amount"]) == ("3", "45.00", "135.00")
        # Y la línea indica «mediana de 12 facturas»
        assert line["price_source"]["kind"] == "history_median"
        assert line["price_source"]["sample_count"] == 12
        assert line["is_material"] is False
        assert quote["customer"]["name"] == CUSTOMER_NAME
        assert quote["customer"]["is_new"] is False
        # Y el presupuesto no se guarda hasta que pulso Confirmar
        assert h.client.get("/api/quotes").json()["items"] == []
        confirmed = h.post(f"/api/pending-actions/{action['id']}/confirm")

        assert confirmed.status_code == 200, confirmed.text
        result = confirmed.json()["result"]
        assert (result["kind"], result["number"]) == ("quote", "P-2026-0001")
        saved = h.client.get(f"/api/quotes/{result['id']}").json()

    assert saved["status"] == "draft"
    [saved_line] = saved["current_version"]["lines"]
    assert (saved_line["quantity"], saved_line["unit_price"]) == ("3", "45.00")
    assert saved_line["price_source"]["sample_count"] == 12


@pytest.mark.req("RF-CO-01")
def test_el_evento_de_la_propuesta_es_lo_mismo_que_se_lee_al_recargar():
    with harness(llm=_script()) as h:
        _scene(h)
        sent = _proposal(h)
        read = h.client.get(f"/api/pending-actions/{sent['id']}").json()

    assert sent == read
    assert PendingActionOut.model_validate(sent).status == "pending"
    # Ni la firma ni la carga tal cual.
    assert not {"payload", "signature", "arguments"} & set(sent)


@pytest.mark.owasp("LLM06")
def test_un_segundo_confirmar_devuelve_el_mismo_presupuesto():
    with harness(llm=_script()) as h:
        _scene(h)
        action = _proposal(h)
        path = f"/api/pending-actions/{action['id']}/confirm"
        first, second = h.post(path), h.post(path)
        quotes = h.client.get("/api/quotes").json()["items"]

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(quotes) == 1


def test_descartar_no_guarda_nada():
    with harness(llm=_script()) as h:
        _scene(h)
        action = _proposal(h)
        response = h.post(f"/api/pending-actions/{action['id']}/discard")
        quotes = h.client.get("/api/quotes").json()["items"]

    assert (response.status_code, response.json()["status"]) == (200, "discarded")
    assert quotes == []


def test_si_un_precio_ha_cambiado_responde_409_y_no_guarda_nada():
    with harness(llm=_script()) as h:
        _scene(h)
        action = _proposal(h)
        with_price_history(h.memory_uow, "70.00", "70.00", "70.00", today=START.date())
        response = h.post(f"/api/pending-actions/{action['id']}/confirm")
        quotes = h.client.get("/api/quotes").json()["items"]

    assert response.status_code == 409
    assert response.json()["type"] == "/problemas/propuesta-desactualizada"
    assert quotes == []


@pytest.mark.owasp("A06")
@pytest.mark.owasp("LLM10")
def test_al_undecimo_confirmar_o_descartar_en_un_minuto_responde_429():
    with harness(llm=_script()) as h:
        _scene(h)
        path = f"/api/pending-actions/{_proposal(h)['id']}/confirm"
        allowed = [h.post(path).status_code for _ in range(MAX_DECISIONS_PER_MINUTE)]
        limited = h.post(path.replace("confirm", "discard"))
        # El tope es por usuario: otro de otra cuenta no lo nota.
        h.post("/api/auth/logout")
        h.register_and_verify("luis@example.com")
        assert h.log_in("luis@example.com").status_code == 204
        other = h.post(path)

    assert allowed == [200] * MAX_DECISIONS_PER_MINUTE
    assert limited.status_code == 429
    assert limited.json()["type"] == "/problemas/demasiadas-peticiones"
    assert 1 <= int(limited.headers["Retry-After"]) <= 60
    assert other.status_code == 404
