"""Límites del chat por cuenta: turnos a la vez, ritmo y admisión previa (S6-04, RNF-16).

Un turno ocupa CPU (seudonimización con spaCy) y una conexión mientras dura el
flujo. ``ChatLimitsMiddleware`` deja como mucho un turno en curso por cuenta y
un número de turnos por minuto; la admisión del caso de uso no deja empezar el
turno de una cuenta sin cupo. Así una cuenta no deja sin chat a las demás.
"""

import asyncio
import json
from dataclasses import replace
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from starlette.requests import Request

from kapataz.api.middleware import ChatLimitsMiddleware
from kapataz.api.routers.chat import (
    CHAT_PATH,
    MAX_CHATS_PER_WINDOW,
)
from kapataz.api.sse import ASSISTANT_LIMIT_REACHED
from kapataz.application.ai_usage.chat_admission import ChatAdmissionGate
from kapataz.application.ai_usage.metering import AiUsageMeter
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.structured_llm import AiRouteSettings, Effort, LlmRoute
from kapataz.bootstrap import build_ai_usage_policy
from kapataz.domain.accounts.errors import NotAuthenticatedError
from kapataz.domain.accounts.model import (
    AuthenticatedUser,
    SessionId,
    TenantId,
    UserId,
    demo_tenant_id,
)
from kapataz.domain.ai_usage.model import TokenCount
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.static_ai_settings import StaticAiSettings
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.fakes.agent_store import InMemoryAgentStore
from tests.fakes.memory_uow import AiUsageRecord, MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm
from tests.support import START, harness, make_settings, parse_sse

pytestmark = [pytest.mark.req("RNF-16"), pytest.mark.owasp("LLM10")]

_ACCOUNT = b"x-cuenta"
_MODE = b"x-modo"


class _Sent:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, message: dict[str, Any]) -> None:
        self.messages.append(message)


class _App:
    """La app de detrás: ``esperar`` se queda dentro hasta ``release``; ``fallar`` lanza."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.calls: list[str] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        headers = dict(scope["headers"])
        self.calls.append(headers.get(_ACCOUNT, b"").decode())
        mode = headers.get(_MODE)
        if mode == b"esperar":
            await self.release.wait()
        elif mode == b"fallar":
            raise RuntimeError("la app falla")


class _Authenticate:
    async def __call__(self, request: Request) -> AuthenticatedUser:
        account = request.headers.get("x-cuenta")
        if account is None:
            raise NotAuthenticatedError("Sin sesión.")
        return AuthenticatedUser(
            user_id=UserId(uuid4()),
            tenant_id=TenantId(uuid5(NAMESPACE_URL, account)),
            email=f"{account}@example.com",
            session_id=SessionId(uuid4()),
        )


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _scope(
    account: str | None = None,
    *,
    mode: str | None = None,
    method: str = "POST",
    path: str = CHAT_PATH,
) -> dict[str, Any]:
    headers = []
    if account is not None:
        headers.append((_ACCOUNT, account.encode()))
    if mode is not None:
        headers.append((_MODE, mode.encode()))
    return {"type": "http", "method": method, "path": path, "headers": headers}


def _middleware(
    app: _App, *, per_account: int = 1, rate: int = 3, window: float = 60.0
) -> tuple[ChatLimitsMiddleware, _Clock]:
    clock = _Clock()
    middleware = ChatLimitsMiddleware(
        app,
        path=CHAT_PATH,
        per_account=per_account,
        rate=rate,
        window_seconds=window,
        busy_retry_seconds=5,
        authenticate=_Authenticate(),
        monotonic=clock,
    )
    return middleware, clock


async def _run(middleware: Any, scope: dict[str, Any]) -> _Sent:
    sent = _Sent()

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    await middleware(scope, receive, sent)
    return sent


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def _assert_429(sent: _Sent, retry_after: bytes) -> None:
    start, body = sent.messages
    assert start["status"] == 429
    assert (b"retry-after", retry_after) in start["headers"]
    assert b"/problemas/demasiadas-peticiones" in body["body"]


@pytest.mark.owasp("A07")
def test_sin_sesion_401_sin_contar_nada():
    app = _App()
    middleware, _ = _middleware(app)

    sent = asyncio.run(_run(middleware, _scope()))

    start, body = sent.messages
    assert start["status"] == 401
    assert b"/problemas/no-autenticado" in body["body"]
    assert app.calls == []
    assert middleware._in_flight == {}
    assert middleware._started == {}


@pytest.mark.owasp("A01")
def test_un_turno_en_curso_por_cuenta_y_otra_cuenta_sigue_entrando():
    app = _App()
    middleware, _ = _middleware(app)

    async def scenario() -> tuple[_Sent, _Sent]:
        held = asyncio.create_task(_run(middleware, _scope("a", mode="esperar")))
        await _settle()
        second = await asyncio.wait_for(_run(middleware, _scope("a")), 0.01)
        other = await asyncio.wait_for(_run(middleware, _scope("b")), 0.01)
        app.release.set()
        await held
        return second, other

    second, other = asyncio.run(scenario())

    _assert_429(second, b"5")
    assert other.messages == []
    assert app.calls == ["a", "b"]
    assert middleware._in_flight == {}


@pytest.mark.req("RF-CF-04")
def test_la_demostracion_gasta_los_limites_de_su_cuenta():
    """Con límites propios, la demostración daría a cada cuenta el doble (docs/08 §6.2)."""
    app = _App()
    middleware, _ = _middleware(app)
    account = TenantId(uuid5(NAMESPACE_URL, "a"))

    class _InDemo(_Authenticate):
        async def __call__(self, request: Request) -> AuthenticatedUser:
            user = await super().__call__(request)
            if user.tenant_id != account or request.headers.get("x-modo") == "esperar":
                return user
            return replace(user, tenant_id=demo_tenant_id(account), demo_of=account)

    middleware._authenticate = _InDemo()

    async def scenario() -> _Sent:
        held = asyncio.create_task(_run(middleware, _scope("a", mode="esperar")))
        await _settle()
        in_demo = await asyncio.wait_for(_run(middleware, _scope("a")), 0.01)
        app.release.set()
        await held
        return in_demo

    _assert_429(asyncio.run(scenario()), b"5")


def test_el_ritmo_por_cuenta_se_corta_y_vuelve_al_salir_de_la_ventana():
    app = _App()
    middleware, clock = _middleware(app, rate=3, window=60.0)

    async def scenario() -> tuple[_Sent, _Sent, _Sent, _Sent]:
        for _ in range(3):
            clock.now += 1
            await _run(middleware, _scope("a"))
        clock.now += 1
        over = await _run(middleware, _scope("a"))
        other = await _run(middleware, _scope("b"))
        # 60 s después del primero, sale de la ventana: entra otro.
        clock.now = 1000.0 + 1 + 60
        again = await _run(middleware, _scope("a"))
        still_over = await _run(middleware, _scope("a"))
        return over, other, again, still_over

    over, other, again, still_over = asyncio.run(scenario())

    # El más antiguo (1001) sale a los 1061; ahora es 1004: 57 s.
    _assert_429(over, b"57")
    assert other.messages == []
    assert again.messages == []
    _assert_429(still_over, b"1")
    assert app.calls == ["a", "a", "a", "b", "a"]


def test_el_hueco_se_libera_si_la_app_falla_o_el_cliente_se_va():
    app = _App()
    middleware, clock = _middleware(app, rate=100)

    async def scenario() -> None:
        with pytest.raises(RuntimeError):
            await _run(middleware, _scope("a", mode="fallar"))
        assert (await _run(middleware, _scope("a"))).messages == []
        inside = asyncio.create_task(_run(middleware, _scope("a", mode="esperar")))
        await _settle()
        inside.cancel()
        with pytest.raises(asyncio.CancelledError):
            await inside
        clock.now += 1
        assert (await _run(middleware, _scope("a"))).messages == []

    asyncio.run(scenario())

    assert middleware._in_flight == {}


def test_otras_rutas_y_metodos_no_cuentan():
    app = _App()
    middleware, _ = _middleware(app, rate=1)

    async def scenario() -> None:
        for _ in range(3):
            await _run(middleware, _scope("a", method="GET"))
            await _run(middleware, _scope("a", path="/api/documents"))

    asyncio.run(scenario())

    assert middleware._started == {}
    assert len(app.calls) == 6


def test_las_cuentas_sin_turnos_recientes_se_olvidan():
    app = _App()
    middleware, clock = _middleware(app, rate=5, window=60.0)

    async def scenario() -> None:
        for account in ("a", "b", "c"):
            await _run(middleware, _scope(account))
        clock.now += 61
        await _run(middleware, _scope("d"))

    asyncio.run(scenario())

    assert len(middleware._started) == 1


def test_los_limites_tienen_que_ser_positivos():
    with pytest.raises(ValueError, match="positivos"):
        ChatLimitsMiddleware(
            _App(),
            path=CHAT_PATH,
            per_account=0,
            rate=1,
            window_seconds=1,
            busy_retry_seconds=1,
            authenticate=_Authenticate(),
        )


# ------------------------------------------------------------- de punta a punta


def _logged_in(h, email: str = "ana@example.com") -> None:
    h.register_and_verify(email)
    assert h.log_in(email).status_code == 204


def _tenant(h) -> TenantId:
    return TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))


@pytest.mark.req("RF-CO-01")
def test_la_api_corta_el_ritmo_de_la_cuenta_con_429_y_retry_after():
    with harness() as h:
        _logged_in(h)
        answered = [h.post("/api/chat", {"message": "hola"}) for _ in range(MAX_CHATS_PER_WINDOW)]
        over = h.post("/api/chat", {"message": "hola"})

    assert [response.status_code for response in answered] == [200] * MAX_CHATS_PER_WINDOW
    assert over.status_code == 429
    assert over.headers["content-type"] == "application/problem+json"
    assert over.json()["type"] == "/problemas/demasiadas-peticiones"
    assert 1 <= int(over.headers["retry-after"]) <= 60


def _spend(factory: MemoryUnitOfWorkFactory, tenant: TenantId, input_tokens: int) -> None:
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=tenant,
        route=LlmRoute.CHAT,
        source_document_id=None,
        reserved_tokens=0,
        started_at=START,
    )
    factory.state.ai_usage[entry.id] = AiUsageRecord(
        entry,
        status=AiUsageStatus.COMPLETED,
        model="fake-llm",
        tokens=TokenCount(input_tokens=input_tokens),
        finished_at=START,
    )


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RN-10")
def test_la_cuenta_sin_cupo_no_empieza_el_turno_y_la_otra_cuenta_sigue():
    llm = RecordingLlm()
    settings = make_settings(ai_monthly_token_limit=1_000)
    factory = MemoryUnitOfWorkFactory()
    meter = AiUsageMeter(
        factory,
        FrozenClock(START),
        build_ai_usage_policy(settings),
        StaticAiSettings({LlmRoute.CHAT: AiRouteSettings(model="fake-llm", effort=Effort.LOW)}),
    )
    gate = ChatAdmissionGate(meter=meter)
    store = InMemoryAgentStore()
    pseudonymizer = FakePseudonymizer()
    with harness(
        settings,
        llm=llm,
        uow_factory=factory,
        llm_binder=meter,
        chat_admission=gate,
        agent_store=store,
        pseudonymizer=pseudonymizer,
    ) as h:
        _logged_in(h, "ana@example.com")
        exhausted = _tenant(h)
        _spend(factory, exhausted, input_tokens=1_000)
        refused = [
            (name, json.loads(data))
            for name, data in parse_sse(h.post("/api/chat", {"message": "hola"}).text)
        ]
        stored_after_refusal = dict(store.conversations)
        runs_after_refusal = dict(store.runs)
        steps_after_refusal = list(store.steps)
        pseudonymized_after_refusal = pseudonymizer.calls
        h.post("/api/auth/logout")
        _logged_in(h, "luis@example.com")
        answered = [name for name, _ in parse_sse(h.post("/api/chat", {"message": "hola"}).text)]

    # Solo el error, sin `conversation`: no se ha guardado ni seudonimizado nada.
    [(name, data)] = refused
    assert name == "error"
    assert data["code"] == "limit_reached"
    assert data["detail"] == ASSISTANT_LIMIT_REACHED
    assert stored_after_refusal == {}
    # S6-R-07: ni turno del agente ni pasos en la traza, y el seudonimizador no
    # ha llegado a correr (la admisión va antes que él).
    assert runs_after_refusal == {}
    assert steps_after_refusal == []
    assert pseudonymized_after_refusal == 0
    assert len(llm.received) == 1
    # El doble está conectado: el turno de la otra cuenta sí ha seudonimizado.
    assert pseudonymizer.calls > 0
    assert answered[0] == "conversation"
    assert answered[-1] == "done"
