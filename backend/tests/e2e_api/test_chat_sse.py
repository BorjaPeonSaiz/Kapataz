"""POST /api/chat por SSE con FakeLlm (RF-CO-01, ADR-002, ADR-008)."""

import asyncio
import json
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from kapataz.api.schemas.chat import ChatErrorOut, ChatSourcesOut, ChatStepOut, ChatUsageOut
from kapataz.api.sse import (
    ASSISTANT_LIMIT_REACHED,
    ASSISTANT_UNAVAILABLE,
    CHAT_EVENT_SCHEMA,
    chat_events,
    inline_schema,
)
from kapataz.application.agent.events import TurnStarted
from kapataz.application.agent.tool_specs import tool_definitions
from kapataz.application.ai_usage.metering import AiUsageMeter
from kapataz.application.ai_usage.monthly_usage import MonthlyUsageReader
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.billing_queries import (
    CustomerMatch,
    InvoiceSummary,
    SourceKind,
    SourceRef,
)
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pseudonymizer import PseudonymizationError
from kapataz.application.ports.structured_llm import (
    AiRouteSettings,
    Effort,
    GlobalLimitReachedError,
    LlmLimitReachedError,
    LlmRoute,
)
from kapataz.bootstrap import build_ai_usage_policy
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import TokenCount
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.policy import AgentRoute
from kapataz.domain.billing.money import Money
from kapataz.domain.customers.model import CustomerId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_llm import FakeFailure, FakeLlm, FakeReply, FakeToolCall
from kapataz.infrastructure.llm.static_ai_settings import StaticAiSettings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.billing_support import add_customer
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm
from tests.support import START, harness, make_settings, parse_sse

if TYPE_CHECKING:
    from pydantic import BaseModel

EMAIL = "ana@example.com"


def _logged_in(h) -> None:
    h.register_and_verify(EMAIL)
    assert h.log_in(EMAIL).status_code == 204


@pytest.mark.req("RF-CO-01")
def test_chat_emite_tokens_en_orden_y_termina_con_done():
    llm = FakeLlm("Hola, esto es una respuesta de prueba.")
    with harness(llm=llm) as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "¿Qué le facturé a García?"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"

    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names == ["conversation"] + ["token"] * len(llm.chunks) + ["sources", "usage", "done"]
    UUID(json.loads(events[0][1])["conversation_id"])
    texts = [json.loads(data)["text"] for name, data in events if name == "token"]
    assert texts == list(llm.chunks)
    assert "".join(texts) == "Hola, esto es una respuesta de prueba."
    assert json.loads(events[-1][1]) == {}


@pytest.mark.req("RF-CO-01")
def test_chat_entrega_el_mensaje_al_llm():
    llm = RecordingLlm()
    with harness(llm=llm) as h:
        _logged_in(h)
        h.post("/api/chat", {"message": "hola"})

    [request] = llm.received
    assert request.route is LlmRoute.CHAT
    assert request.message.text.endswith("</fecha_de_hoy>\nhola")
    assert (request.history, request.steps) == ((), ())
    assert len(request.tools) == len(tool_definitions(AgentRoute.CHAT))
    assert request.system.name == "chat"


@pytest.mark.req("RN-11")
@pytest.mark.req("RNF-17")
@pytest.mark.owasp("LLM02")
def test_chat_seudonimiza_el_mensaje_y_restituye_la_respuesta():
    """El LLM ve [EMAIL_1]; el usuario lee su email, aunque el seudónimo llegue partido."""
    llm = RecordingLlm(script=[FakeReply(text="Le escribo a [EMAIL_1] hoy.")])
    with harness(llm=llm) as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "Escribe a obra@reformas.example mañana"})

    [request] = llm.received
    assert "obra@reformas.example" not in request.message.text
    assert "[EMAIL_1]" in request.message.text
    events = parse_sse(response.text)
    assert events[-1][0] == "done"
    text = "".join(json.loads(data)["text"] for name, data in events if name == "token")
    assert text == "Le escribo a obra@reformas.example hoy."


@pytest.mark.req("RN-11")
@pytest.mark.owasp("A10")
def test_si_la_seudonimizacion_falla_no_se_envia_nada():
    llm = RecordingLlm()
    with harness(llm=llm, pseudonymizer=FakePseudonymizer(fail=True)) as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "hola"})

    assert llm.received == []
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["conversation", "error"]


@pytest.mark.req("RNF-08")
@pytest.mark.parametrize(
    "reply",
    [
        FakeReply(failure=FakeFailure.RATE_LIMITED),
        FakeReply(failure=FakeFailure.SERVER_ERROR),
        FakeReply(failure=FakeFailure.NOT_CONFIGURED),
        FakeReply(text="uno dos tres", failure=FakeFailure.REFUSAL, fail_after_chunks=1),
        FakeReply(text="uno dos tres", failure=FakeFailure.MAX_TOKENS),
    ],
)
def test_los_errores_del_modelo_llegan_como_evento_error(reply):
    with harness(llm=FakeLlm(script=[reply])) as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "hola"})

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert events[-1][0] == "error"
    assert "done" not in [name for name, _ in events]


@pytest.mark.req("RNF-08")
def test_fallo_del_llm_a_mitad_llega_como_evento_error():
    llm = FakeLlm("uno dos tres cuatro", fail_after_chunks=2)
    with harness(llm=llm) as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "hola"})

    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["conversation", "token", "token", "error"]
    detail = json.loads(events[-1][1])["detail"]
    assert detail == "El asistente no está disponible ahora. Inténtalo más tarde."


@pytest.mark.req("RF-CO-01")
def test_chat_sin_sesion_responde_401():
    with harness() as h:
        response = h.post("/api/chat", {"message": "hola"})

    assert response.status_code == 401
    assert response.json()["type"] == "/problemas/no-autenticado"


@pytest.mark.req("RF-CO-01")
@pytest.mark.owasp("A01")
def test_chat_sin_csrf_se_rechaza():
    with harness() as h:
        _logged_in(h)
        response = h.client.post("/api/chat", json={"message": "hola"})

    assert response.status_code == 403


@pytest.mark.req("RF-CO-01")
@pytest.mark.parametrize("message", ["", "x" * 4001])
def test_chat_valida_la_longitud_del_mensaje(message):
    with harness() as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": message})

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"


@pytest.mark.req("RF-CO-01")
def test_chat_admite_4000_caracteres():
    with harness() as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "x" * 4000})

    assert response.status_code == 200


@pytest.mark.req("RN-12")
def test_chat_sin_suscripcion_activa_responde_403():
    subscriptions = FakeSubscriptions()
    with harness(subscriptions=subscriptions) as h:
        _logged_in(h)
        tenant_id = h.client.get("/api/auth/me").json()["tenant_id"]
        subscriptions.deactivate(TenantId(UUID(tenant_id)))
        response = h.post("/api/chat", {"message": "hola"})

    assert response.status_code == 403
    assert response.json()["type"] == "/problemas/suscripcion-inactiva"


@pytest.mark.req("RF-CO-01")
def test_la_conversacion_sigue_con_su_id_y_lleva_el_historial():
    llm = RecordingLlm(script=[FakeReply(text="Primera."), FakeReply(text="Segunda.")])
    with harness(llm=llm) as h:
        _logged_in(h)
        first = parse_sse(h.post("/api/chat", {"message": "hola"}).text)
        conversation_id = json.loads(first[0][1])["conversation_id"]
        second = parse_sse(
            h.post("/api/chat", {"message": "¿y ahora?", "conversation_id": conversation_id}).text
        )

    assert json.loads(second[0][1]) == {"conversation_id": conversation_id}
    assert [turn.role for turn in llm.received[1].history] == ["user", "assistant"]


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_conversacion_de_otro_usuario_responde_404():
    llm = RecordingLlm(script=[FakeReply(text="Hola.")])
    with harness(llm=llm) as h:
        _logged_in(h)
        first = parse_sse(h.post("/api/chat", {"message": "hola"}).text)
        conversation_id = json.loads(first[0][1])["conversation_id"]
        h.post("/api/auth/logout")
        h.register_and_verify("luis@example.com")
        assert h.log_in("luis@example.com").status_code == 204
        response = h.post("/api/chat", {"message": "hola", "conversation_id": conversation_id})

    assert response.status_code == 404
    assert response.json()["type"] == "/problemas/conversacion-no-encontrada"
    assert len(llm.received) == 1


@pytest.mark.req("RNF-04")
def test_el_evento_tool_llega_antes_que_el_texto():
    llm = RecordingLlm(
        script=[
            FakeReply(tool_calls=(FakeToolCall("buscar_clientes", {"texto": "Marta"}),)),
            FakeReply(text="No tienes ningún cliente que se llame así."),
        ]
    )
    with harness(llm=llm) as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "¿Qué le facturé a Marta?"})

    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[:2] == ["conversation", "tool"]
    assert json.loads(events[1][1]) == {"tool": "buscar_clientes"}
    assert names[-1] == "done"
    assert "<resultado_herramienta" in llm.received[1].steps[0].results[0].content.text


@pytest.mark.req("RF-UC-01")
@pytest.mark.req("RNF-08")
def test_el_limite_de_la_cuenta_llega_como_error_con_su_mensaje():
    async def over_limit():
        yield TurnStarted(ConversationId(UUID(int=1)), AgentRunId(UUID(int=2)))
        raise LlmLimitReachedError("La cuenta ha agotado su límite mensual de uso de IA.")

    async def drain() -> list[str]:
        return [chunk async for chunk in chat_events(over_limit())]

    events = parse_sse("".join(asyncio.run(drain())))

    assert [name for name, _ in events] == ["conversation", "error"]
    assert json.loads(events[1][1]) == {"code": "limit_reached", "detail": ASSISTANT_LIMIT_REACHED}


# --- Fase 2.2: pasos, fuentes, uso y códigos de error ----------------------

OLD_INVOICE = UUID(int=601)


def _scripted_billing(h) -> CustomerId:
    """Marta, cliente de la cuenta de la sesión, con una factura importada."""
    tenant_id = TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))
    marta = asyncio.run(add_customer(h.uow_factory, tenant_id))
    queries = h.memory_uow.billing_queries
    queries.customers = (CustomerMatch(id=marta, name="Marta López"),)
    queries.invoices = (
        InvoiceSummary(
            ref=SourceRef(
                kind=SourceKind.HISTORICAL_INVOICE,
                id=OLD_INVOICE,
                number="2025-014",
                issue_date=date(2025, 3, 14),
            ),
            customer_id=marta,
            customer_name="Marta López",
            base=Money.of("100.00"),
            tax=Money.of("21.00"),
        ),
    )
    return marta


def _events(response) -> list[tuple[str, dict[str, Any]]]:
    return [(name, json.loads(data)) for name, data in parse_sse(response.text)]


@pytest.mark.req("RF-CO-07")
@pytest.mark.req("RF-CO-03")
def test_cada_consulta_manda_su_paso_y_el_turno_sus_fuentes_antes_de_done():
    llm = RecordingLlm(
        script=[
            FakeReply(tool_calls=(FakeToolCall("buscar_clientes", {"texto": "Marta"}),)),
            FakeReply(
                tool_calls=(
                    FakeToolCall("listar_facturas", {"cliente_id": "c1", "origen": "historico"}),
                )
            ),
            FakeReply(text="Tiene una factura importada."),
        ]
    )
    with harness(llm=llm) as h:
        _logged_in(h)
        marta = _scripted_billing(h)
        response = h.post("/api/chat", {"message": "¿Qué le facturé a Marta?"})

    events = _events(response)
    names = [name for name, _ in events]
    assert names[:5] == ["conversation", "tool", "step", "tool", "step"]
    assert names[-3:] == ["sources", "usage", "done"]
    search, listing = (data for name, data in events if name == "step")
    assert search == {
        "tool": "buscar_clientes",
        "arguments": {"texto": "Marta"},
        "row_count": 1,
        "failed": False,
    }
    customer = {
        "kind": "customer",
        "id": str(marta),
        "imported": False,
        "document_type": None,
        "number": None,
        "issue_date": None,
        "customer_name": "Marta López",
        "supplier_name": None,
        "quote_status": None,
    }
    # El cliente va con su nombre restituido, nunca como «c1».
    assert listing == {
        "tool": "listar_facturas",
        "arguments": {"cliente_id": customer, "origen": "historico", "limite": 20},
        "row_count": 1,
        "failed": False,
    }
    [sources] = [data for name, data in events if name == "sources"]
    assert sources == {
        "sources": [
            customer,
            {
                "kind": "document",
                "id": str(OLD_INVOICE),
                "imported": True,
                "document_type": "invoice",
                "number": "2025-014",
                "issue_date": "2025-03-14",
                "customer_name": "Marta López",
                "supplier_name": None,
                "quote_status": None,
            },
        ],
        "truncated": False,
    }


@pytest.mark.req("RF-CO-07")
def test_una_consulta_que_falla_manda_su_paso_como_fallida():
    llm = RecordingLlm(
        script=[
            FakeReply(tool_calls=(FakeToolCall("buscar_clientes", {"texto": "Marta"}),)),
            FakeReply(
                tool_calls=(
                    FakeToolCall(
                        "total_facturado",
                        {"cliente_id": "c1", "desde": "2026-01-01", "hasta": "2026-11-30"},
                    ),
                )
            ),
            FakeReply(text="No he podido consultarlo."),
        ]
    )
    with harness(llm=llm) as h:
        _logged_in(h)
        _scripted_billing(h)
        h.memory_uow.billing_queries.invoiced_documents = _failing_query  # type: ignore[method-assign]
        response = h.post("/api/chat", {"message": "¿Cuánto le facturé a Marta?"})

    steps = [data for name, data in _events(response) if name == "step"]
    assert steps[1]["tool"] == "total_facturado"
    assert (steps[1]["row_count"], steps[1]["failed"]) == (None, True)
    assert steps[1]["arguments"]["cliente_id"]["customer_name"] == "Marta López"
    assert _events(response)[-1][0] == "done"


async def _failing_query(**_arguments):
    raise RuntimeError


@pytest.mark.req("RF-CO-03")
def test_sin_consultas_las_fuentes_van_vacias():
    with harness(llm=RecordingLlm(script=[FakeReply(text="Hola.")])) as h:
        _logged_in(h)
        response = h.post("/api/chat", {"message": "hola"})

    [sources] = [data for name, data in _events(response) if name == "sources"]
    assert sources == {"sources": [], "truncated": False}
    assert "step" not in [name for name, _ in _events(response)]


@pytest.mark.req("RF-UC-01")
@pytest.mark.req("RF-UC-02")
def test_el_uso_del_mes_llega_en_cada_turno_con_el_aviso_al_80():
    settings = make_settings(ai_monthly_token_limit=1_000)
    with harness(settings, llm=RecordingLlm(script=[FakeReply(text="Hola.")] * 2)) as h:
        tenant_id, _ = _logged_in_ids(h)
        first = _events(h.post("/api/chat", {"message": "hola"}))
        asyncio.run(_consume(h, tenant_id, input_tokens=830))
        second = _events(h.post("/api/chat", {"message": "hola"}))

    [usage_before] = [data for name, data in first if name == "usage"]
    [usage_after] = [data for name, data in second if name == "usage"]
    # START es el 12/11/2026: el límite se renueva el 1/12 a las 00:00 en Madrid.
    renewal = "2026-12-01T00:00:00+01:00"
    assert usage_before == {
        "percent_used": 0,
        "near_limit": False,
        "limit_reached": False,
        "period_end": renewal,
    }
    assert usage_after == {
        "percent_used": 83,
        "near_limit": True,
        "limit_reached": False,
        "period_end": renewal,
    }


def _logged_in_ids(h) -> tuple[TenantId, UUID]:
    _logged_in(h)
    me = h.client.get("/api/auth/me").json()
    return TenantId(UUID(me["tenant_id"])), UUID(me["user_id"])


async def _consume(h, tenant_id: TenantId, *, input_tokens: int) -> None:
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=tenant_id,
        route=LlmRoute.CHAT,
        source_document_id=None,
        reserved_tokens=input_tokens,
        started_at=h.clock.now(),
    )
    async with h.uow_factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.ai_usage.add(entry)
        await uow.ai_usage.settle(
            entry.id,
            status=AiUsageStatus.COMPLETED,
            model="fake-llm",
            tokens=TokenCount(input_tokens=input_tokens),
            finished_at=h.clock.now(),
        )
        await uow.commit()


@pytest.mark.req("RF-UC-02")
def test_el_limite_alcanzado_lleva_su_codigo_y_la_fecha_de_renovacion():
    renewal = datetime(2026, 12, 1, tzinfo=ZoneInfo("Europe/Madrid"))

    async def over_limit():
        yield TurnStarted(ConversationId(UUID(int=1)), AgentRunId(UUID(int=2)))
        raise LlmLimitReachedError("límite", period_end=renewal)

    async def drain() -> list[str]:
        return [chunk async for chunk in chat_events(over_limit())]

    [_, (name, data)] = parse_sse("".join(asyncio.run(drain())))

    assert name == "error"
    assert json.loads(data) == {
        "code": "limit_reached",
        "detail": ASSISTANT_LIMIT_REACHED,
        "period_end": "2026-12-01T00:00:00+01:00",
    }


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RNF-08")
def test_el_tope_global_llega_como_no_disponible_y_sin_fecha_de_renovacion():
    # ADR-028 (Borja, 08/12/2026): el usuario no ha gastado su límite.
    renewal = datetime(2026, 12, 1, tzinfo=ZoneInfo("Europe/Madrid"))

    async def platform_paused():
        yield TurnStarted(ConversationId(UUID(int=1)), AgentRunId(UUID(int=2)))
        raise GlobalLimitReachedError("tope global", period_end=renewal)

    async def drain() -> list[str]:
        return [chunk async for chunk in chat_events(platform_paused())]

    [_, (name, data)] = parse_sse("".join(asyncio.run(drain())))

    assert name == "error"
    assert json.loads(data) == {"code": "unavailable", "detail": ASSISTANT_UNAVAILABLE}


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RNF-08")
def test_con_el_tope_global_alcanzado_el_chat_no_llama_al_modelo_y_dice_no_disponible():
    llm = RecordingLlm(script=[FakeReply(text="Hola.")])
    settings = make_settings(ai_global_monthly_token_limit=1_000)
    factory = MemoryUnitOfWorkFactory()
    # El chat contado como con Claude (``build_chat_binder``), con el doble del modelo.
    meter = AiUsageMeter(
        factory,
        FrozenClock(START),
        build_ai_usage_policy(settings),
        StaticAiSettings({LlmRoute.CHAT: AiRouteSettings(model="fake-llm", effort=Effort.LOW)}),
    )
    with harness(settings, llm=llm, uow_factory=factory, llm_binder=meter) as h:
        tenant_id, _ = _logged_in_ids(h)
        # Lo gasta otra cuenta: la de la sesión no ha consumido nada.
        asyncio.run(_consume(h, TenantId(uuid4()), input_tokens=1_000))
        events = _events(h.post("/api/chat", {"message": "hola"}))
        reader = MonthlyUsageReader(h.uow_factory, h.clock, build_ai_usage_policy(settings))
        status = asyncio.run(reader.status(tenant_id))

    assert llm.received == []
    assert events[-1] == ("error", {"code": "unavailable", "detail": ASSISTANT_UNAVAILABLE})
    assert "usage" not in [name for name, _ in events]
    # El uso del mes de la cuenta no dice «límite alcanzado».
    assert (status.percent_used, status.limit_reached) == (0, False)


@pytest.mark.req("RNF-08")
@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (LlmUnavailableError("caído"), "unavailable"),
        (PseudonymizationError("falla"), "unavailable"),
        (RuntimeError("fallo nuestro"), "other"),
    ],
)
def test_cada_error_del_chat_lleva_su_codigo(failure, code):
    async def failing():
        yield TurnStarted(ConversationId(UUID(int=1)), AgentRunId(UUID(int=2)))
        raise failure

    async def drain() -> list[str]:
        return [chunk async for chunk in chat_events(failing())]

    [_, (name, data)] = parse_sse("".join(asyncio.run(drain())))

    assert name == "error"
    body = json.loads(data)
    assert body["code"] == code
    assert set(body) == {"code", "detail"}
    assert "fallo nuestro" not in body["detail"]


@pytest.mark.req("RF-CO-01")
@pytest.mark.req("RF-CO-07")
def test_todos_los_eventos_del_turno_cumplen_su_esquema_publicado():
    """schemathesis solo valida los primeros eventos del flujo: aquí, todos, con sus modelos."""
    llm = RecordingLlm(
        script=[
            FakeReply(tool_calls=(FakeToolCall("buscar_clientes", {"texto": "Marta"}),)),
            FakeReply(text="Es Marta."),
        ]
    )
    with harness(llm=llm) as h:
        _logged_in(h)
        _scripted_billing(h)
        response = h.post("/api/chat", {"message": "¿Quién es Marta?"})

    models: dict[str, type[BaseModel]] = {
        "step": ChatStepOut,
        "sources": ChatSourcesOut,
        "usage": ChatUsageOut,
        "error": ChatErrorOut,
    }
    published = {
        option["properties"]["event"]["const"]: option["properties"]["data"]["contentSchema"]
        for option in CHAT_EVENT_SCHEMA["oneOf"]
    }
    events = parse_sse(response.text)
    assert {name for name, _ in events} <= set(published)
    for name, data in events:
        if name in models:
            model = models[name]
            # Sin campos de más ni de menos: el modelo prohíbe los extra.
            assert model.model_validate_json(data).model_dump(mode="json") == json.loads(data)
            assert published[name] == inline_schema(model)
        else:
            assert set(json.loads(data)) == set(published[name].get("properties", {}))
