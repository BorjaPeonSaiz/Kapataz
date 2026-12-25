"""Adaptadores falsos y de seguridad del Bloque 1."""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from procrastinate.testing import InMemoryConnector

from kapataz import worker as worker_module
from kapataz.application.ports.llm import LlmUnavailableError, TextDelta
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.source_document import DocumentStatus
from kapataz.infrastructure.clock import FrozenClock, SystemClock
from kapataz.infrastructure.email.fake_email import FakeEmail
from kapataz.infrastructure.llm.fake_llm import DEFAULT_REPLY, FakeLlm
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.persistence.database import to_async_url
from kapataz.infrastructure.queue.sql_queue import INGEST_DOCUMENT_TASK
from kapataz.infrastructure.queue.worker_app import (
    build_procrastinate_app,
    heartbeat_is_fresh,
    run_worker,
)
from kapataz.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from tests.billing_support import SEED_AT
from tests.chat_support import chat_request
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import fast_hasher, make_settings


async def _collect(llm: FakeLlm) -> list[str]:
    return [
        event.text
        async for event in llm.stream_chat(chat_request("hola"))
        if isinstance(event, TextDelta)
    ]


@pytest.mark.infra("doble FakeLlm (ADR-008)")
def test_fake_llm_es_determinista_y_trocea_la_respuesta():
    first = asyncio.run(_collect(FakeLlm()))
    second = asyncio.run(_collect(FakeLlm()))
    assert first == second
    assert len(first) > 1
    assert "".join(first) == DEFAULT_REPLY


@pytest.mark.infra("doble FakeLlm; RNF-08 se comprueba en la API (test_health, test_chat_sse)")
def test_fake_llm_simula_caida():
    llm = FakeLlm("a b c", fail_after_chunks=1)
    with pytest.raises(LlmUnavailableError):
        asyncio.run(_collect(llm))
    assert asyncio.run(FakeLlm(available=False).is_available()) is False


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("A09")
def test_los_dobles_de_la_app_no_guardan_lo_que_reciben(captured_logs):
    """M-05 del Bloque 1: con LLM_BACKEND=fake o EMAIL_BACKEND=fake no se acumula nada."""
    email = FakeEmail()
    to = EmailAddress.parse("ana@example.com")
    asyncio.run(email.send_email_verification(to, "https://kapataz.test/v?token=secreto"))
    llm = FakeLlm()
    asyncio.run(_collect(llm))

    assert vars(email) == {}
    assert not [name for name in vars(llm) if name.startswith(("received", "sent"))]
    output = captured_logs.getvalue()
    assert "email_no_enviado" in output
    assert "ana@example.com" not in output
    assert "secreto" not in output


@pytest.mark.infra("doble FakeSubscriptions; RN-12 se comprueba en test_chat_sse")
def test_fake_subscriptions_activa_por_defecto():
    subscriptions = FakeSubscriptions()
    tenant = TenantId(uuid4())
    assert asyncio.run(subscriptions.is_active(tenant))
    subscriptions.deactivate(tenant)
    assert not asyncio.run(subscriptions.is_active(tenant))


@pytest.mark.infra("relojes del puerto Clock (ADR-001)")
def test_relojes():
    assert SystemClock().now().tzinfo is UTC
    start = datetime(2026, 1, 1, tzinfo=UTC)
    clock = FrozenClock(start)
    clock.advance(timedelta(minutes=5))
    assert clock.now() == start + timedelta(minutes=5)
    with pytest.raises(ValueError, match="zona horaria"):
        FrozenClock(datetime(2026, 1, 1))  # noqa: DTZ001


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A04")
def test_a04_password_argon2id():
    hasher = Argon2PasswordHasher()
    hashed = asyncio.run(hasher.hash("caballo-grapa-bateria"))
    assert hashed.startswith("$argon2id$")
    assert asyncio.run(hasher.verify(hashed, "caballo-grapa-bateria"))
    assert not asyncio.run(hasher.verify(hashed, "otra-cosa"))
    assert not asyncio.run(hasher.verify("no-es-un-hash", "otra-cosa"))


@pytest.mark.infra("hasher de apoyo de las pruebas")
def test_hasher_de_pruebas_tambien_es_argon2id():
    assert asyncio.run(fast_hasher().hash("x" * 12)).startswith("$argon2id$")


@pytest.mark.req("RN-13")
def test_configuracion_lee_la_lista_de_emails_separada_por_comas():
    settings = make_settings(
        registration_open=False, registration_allowlist="Ana@Example.com, ,luis@example.com"
    )
    assert [email.value for email in settings.registration_allowlist] == [
        "ana@example.com",
        "luis@example.com",
    ]


@pytest.mark.infra("los errores de configuración no vuelcan secretos")
def test_configuracion_no_vuelca_secretos_en_errores():
    with pytest.raises(ValueError, match="SECRET_KEY") as error:
        make_settings(secret_key="corta-y-secreta")
    assert "corta-y-secreta" not in str(error.value)


@pytest.mark.infra("driver de la base de datos")
@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@db:5432/kapataz",
        "postgres://u:p@db:5432/kapataz",
        "postgresql+psycopg://u:p@db:5432/kapataz",
    ],
)
def test_url_de_base_de_datos_usa_asyncpg(url):
    assert to_async_url(url).drivername == "postgresql+asyncpg"


# ---------------------------------------------------------------- worker (ADR-026)


class _CountingProbe:
    def __init__(self) -> None:
        self.pings = 0

    async def ping(self) -> bool:
        self.pings += 1
        return True


class _WaitForHeartbeat:
    """Intérprete que no termina hasta ver el latido: el worker late mientras trabaja."""

    def __init__(self, heartbeat: Path) -> None:
        self.heartbeat = heartbeat
        self.saw_heartbeat = False

    async def interpret(self, document, text):
        del document, text
        for _ in range(200):
            if self.heartbeat.exists():
                self.saw_heartbeat = True
                break
            await asyncio.sleep(0.01)


@pytest.mark.infra("arranque, latido y parada del worker; no mide la disponibilidad de RNF-03")
def test_worker_arranca_late_procesa_la_cola_y_para_al_cancelarlo(tmp_path, captured_logs):
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    tenant_id = TenantId(uuid4())
    document = asyncio.run(
        ImportDocument(factory, storage, FrozenClock(SEED_AT)).execute(
            tenant_id, "Factura.pdf", b"%PDF-1.7"
        )
    )
    heartbeat_path = tmp_path / "latido"
    interpreter = _WaitForHeartbeat(heartbeat_path)
    ingest = IngestDocument(
        factory,
        storage,
        ReadDocumentText(FakePdfText(["Factura"]), FakeOcr()),
        interpreter,
        photos=FakePhotoConverter(),
    )
    probe = _CountingProbe()
    app = build_procrastinate_app("postgresql://kapataz@localhost/kapataz")

    async def scenario() -> None:
        with app.replace_connector(InMemoryConnector()) as memory_app:
            await memory_app.configure_task(INGEST_DOCUMENT_TASK).defer_async(
                tenant_id=str(tenant_id), document_id=str(document.id)
            )
            worker = asyncio.create_task(
                run_worker(
                    memory_app,
                    ingest,
                    probe,
                    heartbeat_path=heartbeat_path,
                    install_signal_handlers=False,
                )
            )
            # Espera (wait=True) con la cola vacía hasta que se le pide parar.
            for _ in range(500):
                if factory.state.documents[document.id].status is DocumentStatus.READ:
                    break
                await asyncio.sleep(0.01)
            assert not worker.done()
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(worker, timeout=10)
            pings = probe.pings
            await asyncio.sleep(0.05)
            # Parado el worker, el latido también para.
            assert probe.pings == pings

    asyncio.run(scenario())

    assert factory.state.documents[document.id].status is DocumentStatus.READ
    assert interpreter.saw_heartbeat
    assert heartbeat_is_fresh(heartbeat_path, now=time.time())
    lines = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    # Al arrancar, procrastinate encola las periódicas de los últimos minutos (la
    # limpieza de transcripciones va cada 5): según el reloj, alguna corre antes de
    # parar, y aquí no tiene su caso de uso. Lo que se mira es la ingesta.
    events = [
        line["event"]
        for line in lines
        if line.get("logger") == "kapataz.worker" and not line["event"].endswith("_sin_configurar")
    ]
    assert events == ["worker_iniciado", "ingesta_terminada", "worker_detenido"]


@pytest.mark.infra("punto de entrada del contenedor (python -m kapataz.worker)")
def test_el_proceso_worker_arranca_con_la_configuracion(monkeypatch):
    settings = make_settings()
    received: list[object] = []

    async def fake_run_worker_process(given):
        received.append(given)

    monkeypatch.setattr(worker_module, "Settings", lambda: settings)
    monkeypatch.setattr(worker_module, "run_worker_process", fake_run_worker_process)

    worker_module.main()

    assert received == [settings]
