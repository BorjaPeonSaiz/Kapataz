"""Prueba de caos de ADR-018: el navegador se cierra con una propuesta abierta.

La tarjeta ya ha llegado (evento ``proposal``) y el usuario cierra el navegador a
mitad del turno, antes de ``done``. El servidor ASGI avisa de dos formas, y se
prueban las dos: con ``http.disconnect`` (ASGI 2.3, la de uvicorn) y con un
``OSError`` al escribir (2.4). Con el navegador cerrado se pierde también la
conversación guardada en ``sessionStorage``: la propuesta queda huérfana.

Lo que tiene que pasar:

- no se escribe nada: el presupuesto solo existe si alguien pulsa Confirmar (RN-04);
- el turno queda cerrado como «cortada» y suelta su hueco: el siguiente mensaje
  de la cuenta no recibe un 429;
- la propuesta sigue pendiente: quien vuelva antes de 30 minutos la confirma una
  sola vez;
- pasados los 30 minutos caduca, y confirmarla no escribe nada.

Se llama a la app ASGI directamente, en el bucle del ``TestClient``: su
transporte lee la respuesta entera y no sabe cortarla a medias. Datos
sintéticos (ADR-020).
"""

import asyncio
import json
from typing import TYPE_CHECKING, Any
from uuid import UUID

import anyio
import anyio.lowlevel
import pytest

from kapataz.api.csrf import CSRF_HEADER
from kapataz.application.ports.billing_queries import CustomerMatch
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.pending_action import PENDING_ACTION_TTL
from kapataz.domain.assistant.trace import AgentRunOutcome
from kapataz.infrastructure.llm.fake_llm import FakeLlm, FakeReply, FakeToolCall
from tests.fakes.agent_store import InMemoryAgentStore
from tests.proposal_support import CUSTOMER_NAME, LIGHT_POINT, TWELVE_PRICES, with_price_history
from tests.quote_support import add_named_customer
from tests.support import START, Harness, harness, parse_sse

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.owasp("LLM06")]

EMAIL = "ana@example.com"
ASKED = "presupuesto para Ana Gil, tres puntos de luz"
# ASGI 2.3: el servidor manda ``http.disconnect``; 2.4: la escritura falla.
LEAVING = ["2.3", "2.4"]


class BrowserClosedError(OSError):
    """El servidor ya no puede escribir: el navegador se ha cerrado (ASGI 2.4)."""


def _turn() -> list[FakeReply]:
    return [
        FakeReply(text="", tool_calls=(FakeToolCall("buscar_clientes", {"texto": "Ana Gil"}),)),
        FakeReply(
            text="",
            tool_calls=(
                FakeToolCall(
                    "proponer_presupuesto",
                    {
                        "cliente_id": "c1",
                        "lineas": [{"concepto": LIGHT_POINT, "cantidad": "3", "unidad": "ud"}],
                    },
                ),
            ),
        ),
        FakeReply(text="Te dejo la propuesta para que la revises."),
    ]


def _scene(h: Harness) -> None:
    """Hay una Ana Gil y el punto de luz tiene historial de precios."""
    h.register_and_verify(EMAIL)
    assert h.log_in(EMAIL).status_code == 204
    tenant = TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))
    with_price_history(h.memory_uow, *TWELVE_PRICES, today=START.date())
    customer_id = asyncio.run(add_named_customer(h.uow_factory, tenant, CUSTOMER_NAME))
    h.memory_uow.billing_queries.customers = (CustomerMatch(id=customer_id, name=CUSTOMER_NAME),)


def _scope(h: Harness, spec_version: str, body: bytes) -> dict[str, Any]:
    cookies = "; ".join(f"{name}={value}" for name, value in h.client.cookies.items())
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/api/chat",
        "raw_path": b"/api/chat",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"cookie", cookies.encode()),
            (CSRF_HEADER.lower().encode(), h.csrf_token().encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 443),
    }


def _chat_and_close_the_browser(h: Harness, spec_version: str) -> list[str]:
    """Pide el presupuesto y se va en cuanto llega la tarjeta; da los eventos recibidos."""
    body = json.dumps({"message": ASKED}).encode()
    received = bytearray()
    gone = anyio.Event()
    asked = False

    async def receive() -> dict[str, Any]:
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": body, "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if gone.is_set():
            if spec_version == "2.4":
                raise BrowserClosedError
            # La conexión ya no avanza: la escritura espera hasta que se cancela.
            await anyio.sleep_forever()
        if message["type"] == "http.response.start":
            assert message["status"] == 200
            return
        received.extend(message.get("body", b""))
        if b"event: proposal" in received:
            gone.set()

    async def run() -> None:
        app: Callable[..., Awaitable[None]] = h.app
        await app(_scope(h, spec_version, body), receive, send)
        # El turno se cierra al soltar su flujo: se deja correr al bucle.
        for _ in range(10):
            await anyio.lowlevel.checkpoint()

    portal = h.client.portal
    assert portal is not None
    portal.call(run)
    return [name for name, _ in parse_sse(received.decode())]


def _pending_id(h: Harness) -> str:
    [action] = h.memory_uow.state.pending_actions.values()
    return str(action.id)


@pytest.mark.parametrize("spec_version", LEAVING)
def test_con_el_navegador_cerrado_no_se_escribe_nada_y_el_turno_se_cierra(spec_version):
    with harness(llm=FakeLlm(script=_turn() * 2)) as h:
        _scene(h)

        seen = _chat_and_close_the_browser(h, spec_version)

        assert "proposal" in seen
        assert "done" not in seen
        assert h.client.get("/api/quotes").json()["items"] == []
        action = h.client.get(f"/api/pending-actions/{_pending_id(h)}").json()
        assert action["status"] == "pending"
        store = h.agent_store
        assert isinstance(store, InMemoryAgentStore)
        finished = store.only_run().finished
        assert finished is not None
        assert finished.outcome is AgentRunOutcome.CUT
        # El hueco del turno se ha soltado: la cuenta puede volver a escribir.
        again = h.post("/api/chat", {"message": ASKED})
        assert again.status_code == 200, again.text
        assert ("done", "{}") in parse_sse(again.text)


def test_al_volver_antes_de_que_caduque_se_confirma_una_sola_vez():
    with harness(llm=FakeLlm(script=_turn())) as h:
        _scene(h)
        _chat_and_close_the_browser(h, "2.3")
        path = f"/api/pending-actions/{_pending_id(h)}"
        h.clock.advance(PENDING_ACTION_TTL / 2)
        assert h.log_in(EMAIL).status_code == 204

        first, second = h.post(f"{path}/confirm"), h.post(f"{path}/confirm")
        quotes = h.client.get("/api/quotes").json()["items"]

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first.json()["status"] == "executed"
    assert len(quotes) == 1


def test_al_volver_tras_la_caducidad_no_se_escribe_nada():
    with harness(llm=FakeLlm(script=_turn())) as h:
        _scene(h)
        _chat_and_close_the_browser(h, "2.3")
        path = f"/api/pending-actions/{_pending_id(h)}"
        h.clock.advance(PENDING_ACTION_TTL)
        assert h.log_in(EMAIL).status_code == 204

        response = h.post(f"{path}/confirm")
        read = h.client.get(path).json()
        quotes = h.client.get("/api/quotes").json()["items"]

    assert response.status_code == 409
    assert response.json()["type"] == "/problemas/accion-pendiente-caducada"
    assert read["status"] == "expired"
    assert quotes == []
