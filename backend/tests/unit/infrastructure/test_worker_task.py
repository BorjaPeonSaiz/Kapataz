"""La tarea de ingesta del worker y su latido, sin PostgreSQL (ADR-026)."""

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument, RetryIngestionError
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.source_document import DocumentStatus, FailureReason
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.queue import worker_app
from kapataz.infrastructure.queue.worker_app import (
    HEARTBEAT_FILE,
    HEARTBEAT_MAX_AGE_SECONDS,
    INGEST_CONTEXT_KEY,
    MAX_RETRIES,
    VOICE_HEARTBEAT_FILE,
    InvalidJobError,
    beat,
    heartbeat_is_fresh,
    ingest_document_task,
    procrastinate_conninfo,
)
from tests.billing_support import SEED_AT
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RF-IN-01")

FILENAME = "Factura Construcciones Ruiz 12345678Z.pdf"
COMPOSE = Path(__file__).resolve().parents[4] / "docker-compose.yml"


@dataclass
class FakeJob:
    attempts: int = 0
    id: int = 1


@dataclass
class FakeContext:
    job: FakeJob
    additional_context: dict[str, Any] = field(default_factory=dict)


class BrokenInterpreter:
    async def interpret(self, document, text):
        msg = f"fallo con datos: {document.filename}"
        raise RuntimeError(msg)


def _setup(interpreter=None):
    factory, storage = MemoryUnitOfWorkFactory(), MemoryFileStorage()
    tenant_id = TenantId(uuid4())
    document = asyncio.run(
        ImportDocument(factory, storage, FrozenClock(SEED_AT)).execute(
            tenant_id, FILENAME, b"%PDF-1.7"
        )
    )
    ingest = IngestDocument(
        factory,
        storage,
        ReadDocumentText(FakePdfText(["Factura"]), FakeOcr()),
        interpreter or PendingInterpreter(),
        photos=FakePhotoConverter(),
    )
    return factory, ingest, tenant_id, document


def _run(ingest, attempts=0, **kwargs):
    context = FakeContext(FakeJob(attempts), {INGEST_CONTEXT_KEY: ingest})
    asyncio.run(ingest_document_task(context, **kwargs))  # type: ignore[arg-type]


def test_la_tarea_procesa_el_documento_de_su_cuenta(captured_logs):
    factory, ingest, tenant_id, document = _setup()

    _run(ingest, tenant_id=str(tenant_id), document_id=str(document.id))

    assert factory.state.documents[document.id].status is DocumentStatus.READ
    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert line["event"] == "ingesta_terminada"
    assert line["estado"] == "read"
    assert line["tenant_id"] == str(tenant_id)
    assert line["use_case"] == "IngestDocument"
    assert isinstance(line["duracion_ms"], int)


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    "args",
    [{}, {"document_id": str(uuid4())}, {"tenant_id": "", "document_id": str(uuid4())}],
    ids=["sin-nada", "sin-cuenta", "cuenta-vacia"],
)
def test_una_tarea_sin_cuenta_se_rechaza_sin_tocar_datos(args, captured_logs):
    factory, ingest, _, document = _setup()

    with pytest.raises(InvalidJobError):
        _run(ingest, **args)

    assert factory.state.documents[document.id].status is DocumentStatus.UPLOADED
    assert '"event": "tarea_rechazada"' in captured_logs.getvalue()


@pytest.mark.owasp("A09")
def test_un_error_inesperado_se_reintenta_y_no_registra_datos_del_documento(captured_logs):
    factory, ingest, tenant_id, document = _setup(BrokenInterpreter())
    args = {"tenant_id": str(tenant_id), "document_id": str(document.id)}

    with pytest.raises(RetryIngestionError):
        _run(ingest, attempts=0, **args)
    assert factory.state.documents[document.id].status is DocumentStatus.READ

    # En el último intento queda fallido con el motivo interno, sin excepción.
    _run(ingest, attempts=MAX_RETRIES, **args)
    stored = factory.state.documents[document.id]
    assert stored.status is DocumentStatus.FAILED
    assert stored.failure is FailureReason.INTERNAL

    logs = captured_logs.getvalue()
    assert '"error_type": "RuntimeError"' in logs
    # Ni el nombre del fichero (que lleva un nombre y un NIF) ni el mensaje del error.
    assert "Ruiz" not in logs
    assert "12345678Z" not in logs
    assert "fallo con datos" not in logs


class HangingInterpreter:
    """Un documento que no termina: la tarea entera tiene un tiempo máximo."""

    async def interpret(self, document, text):
        await asyncio.sleep(3600)


@pytest.mark.req("RNF-08")
@pytest.mark.owasp("LLM10")
def test_una_tarea_que_agota_su_tiempo_falla_sin_reintento_automatico(monkeypatch, captured_logs):
    monkeypatch.setattr(worker_app, "INGESTION_TIMEOUT_SECONDS", 0.05)
    factory, ingest, tenant_id, document = _setup(HangingInterpreter())

    # Ni en el primer intento se repite: volvería a pagar las llamadas hechas.
    _run(ingest, attempts=0, tenant_id=str(tenant_id), document_id=str(document.id))

    stored = factory.state.documents[document.id]
    assert stored.status is DocumentStatus.FAILED
    assert stored.failure is FailureReason.INTERNAL
    assert stored.failure.is_retriable  # a mano, sí
    events = [json.loads(raw)["event"] for raw in captured_logs.getvalue().splitlines()]
    assert events == ["ingesta_tiempo_agotado", "ingesta_terminada"]


def test_la_url_de_la_app_sirve_para_psycopg():
    assert (
        procrastinate_conninfo("postgresql+asyncpg://app:secreto@db:5432/kapataz")
        == "postgresql://app:secreto@db:5432/kapataz"
    )
    assert procrastinate_conninfo("postgres://app:x@db/k") == "postgresql://app:x@db/k"
    with pytest.raises(ValueError, match="PostgreSQL"):
        procrastinate_conninfo("mysql://app:x@db/k")


class FakeProbe:
    def __init__(self, alive: bool) -> None:
        self.alive = alive

    async def ping(self) -> bool:
        return self.alive


def test_el_latido_solo_se_da_si_la_base_de_datos_responde(tmp_path):
    path = tmp_path / "latido"

    assert asyncio.run(beat(FakeProbe(alive=False), path)) is False
    assert not heartbeat_is_fresh(path, now=time.time())

    assert asyncio.run(beat(FakeProbe(alive=True), path)) is True
    assert heartbeat_is_fresh(path, now=time.time())
    # Un latido viejo es un worker caído o bloqueado.
    assert not heartbeat_is_fresh(path, now=time.time() + HEARTBEAT_MAX_AGE_SECONDS + 1)


def test_el_healthcheck_de_compose_mira_el_latido_del_worker():
    compose = COMPOSE.read_text(encoding="utf-8")
    worker = compose.split("  kapataz-worker:", 1)[1].split("\n  kapataz-voz:", 1)[0]
    worker = worker.split("\n  # Transcripción de la voz", 1)[0]
    assert str(HEARTBEAT_FILE.as_posix()) in worker
    assert f"< {int(HEARTBEAT_MAX_AGE_SECONDS)}" in worker
    assert "cmdline" not in worker


@pytest.mark.req("RF-VO-02")
def test_el_healthcheck_de_compose_mira_el_latido_de_kapataz_voz():
    compose = COMPOSE.read_text(encoding="utf-8")
    voice = compose.split("\n  kapataz-voz:", 1)[1].split("\n  # Herramientas de operador", 1)[0]
    assert "kapataz.voice_worker" in voice
    assert str(VOICE_HEARTBEAT_FILE.as_posix()) in voice
    assert f"< {int(HEARTBEAT_MAX_AGE_SECONDS)}" in voice
