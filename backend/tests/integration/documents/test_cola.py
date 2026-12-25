"""La cola de ingesta con PostgreSQL y un worker de procrastinate real (ADR-026).

- La tarea se encola en la transacción que crea el documento: si no se
  confirma, no hay tarea.
- Cada tarea fija su cuenta (RN-10): una tarea con el documento de otra cuenta
  no lo ve, y una sin cuenta se rechaza sin reintentos.
- Reparto justo: la tarea de una cuenta no espera a que terminen todas las de
  otra que encoló muchas antes.
- Un PDF que falla queda con su motivo y no detiene la cola.
- Caos: lo encolado con el worker parado se procesa al volver, y la tarea de un
  worker que murió a mitad se vuelve a encolar.

psycopg (el driver de procrastinate) no funciona con el bucle por defecto de
Windows (Proactor): estas pruebas usan ``SelectorEventLoop``, que en Linux es
el de siempre.
"""

import asyncio
import json
from collections.abc import Coroutine
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import procrastinate
import pytest

from kapataz.application.ports.pdf import PdfRejectedError, PdfRejectionReason, PdfText
from kapataz.application.ports.repositories import TenantMismatchError
from kapataz.application.use_cases.import_document import (
    ImportDocument,
    photos_file_key,
    source_file_key,
)
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.source_document import DocumentStatus, FailureReason
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.queue.sql_queue import (
    INDEX_DOCUMENT_TASK,
    INDEXING_QUEUE,
    INGEST_DOCUMENT_TASK,
    INGESTION_QUEUE,
)
from kapataz.infrastructure.queue.worker_app import (
    INGEST_CONTEXT_KEY,
    MAX_STALLED_REQUEUES,
    build_procrastinate_app,
    procrastinate_conninfo,
    retry_stalled_jobs,
    run_worker,
)
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import add_approved, add_document, new_document
from tests.integration import conftest as integration
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

pytestmark = pytest.mark.req("RF-IN-01")

ENCRYPTED_MARK = b"cifrado"


def _run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


class _RejectsEncrypted:
    """Lee cualquier PDF salvo los que llevan la marca, que rechaza como cifrados."""

    def __init__(self) -> None:
        self._reader = FakePdfText(["Factura"])

    async def read_text(self, data: bytes) -> PdfText:
        if ENCRYPTED_MARK in data:
            raise PdfRejectedError(PdfRejectionReason.ENCRYPTED)
        return await self._reader.read_text(data)

    async def render_pages(self, data: bytes, page_numbers):
        return await self._reader.render_pages(data, page_numbers)


class _RecordingInterpreter:
    """Apunta en qué orden y en qué cuenta llega cada documento; no interpreta."""

    def __init__(self) -> None:
        self.seen: list[tuple[object, object]] = []

    async def interpret(self, document, text):
        del text
        self.seen.append((document.tenant_id, document.id))


class _AliveProbe:
    async def ping(self) -> bool:
        return True


class Queue:
    """Importación, cola y worker sobre la base de datos de pruebas."""

    def __init__(self, database: integration.TestDatabase, factory, uploads: Path) -> None:
        self.database = database
        self.factory = factory
        self.storage = LocalFileStorage(uploads)
        self.interpreter = _RecordingInterpreter()
        self.importer = ImportDocument(factory, self.storage, FrozenClock(SEED_AT))
        self.heartbeat = uploads / "latido"

    def app(self) -> procrastinate.App:
        url = self.database.urls[APP_ROLE].render_as_string(hide_password=False)
        options = f"-c role={APP_ROLE}" if self.database.set_role else ""
        return build_procrastinate_app(procrastinate_conninfo(url), connection_options=options)

    def import_pdf(self, tenant_id, content: bytes | None = None):
        data = content if content is not None else f"%PDF-1.7 {uuid4()}".encode()
        return asyncio.run(self.importer.execute(tenant_id, "Factura.pdf", data))

    def ingest(self) -> IngestDocument:
        return IngestDocument(
            self.factory,
            self.storage,
            ReadDocumentText(_RejectsEncrypted(), FakeOcr()),
            self.interpreter,
            photos=FakePhotoConverter(),
        )

    def run_worker(self) -> None:
        """Procesa la cola hasta vaciarla, con un worker real de procrastinate."""
        _run(
            run_worker(
                self.app(),
                self.ingest(),
                _AliveProbe(),
                heartbeat_path=self.heartbeat,
                wait=False,
                install_signal_handlers=False,
            )
        )

    def status(self, tenant_id, document_id) -> tuple[str, str | None]:
        [row] = run_sql(
            self.database,
            OWNER_ROLE,
            "SELECT status, failure FROM source_documents WHERE tenant_id = :t AND id = :d",
            {"t": tenant_id, "d": document_id},
        )
        return tuple(row)

    def jobs(self, tenant_id) -> list[tuple[Any, ...]]:
        return [
            tuple(row)
            for row in run_sql(
                self.database,
                OWNER_ROLE,
                "SELECT queue_name, task_name, priority, lock, lock_mode::text, args, status::text "
                "FROM procrastinate.procrastinate_jobs WHERE lock = :lock ORDER BY id",
                {"lock": f"cuenta:{tenant_id}"},
            )
        ]


@pytest.fixture
def queue(database, app_factory, tmp_path) -> Queue:
    return Queue(database, app_factory, tmp_path)


def test_importar_encola_solo_identificadores_y_con_prioridad_decreciente(queue, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))

    first = queue.import_pdf(tenant_id)
    second = queue.import_pdf(tenant_id)

    lock = f"cuenta:{tenant_id}"
    assert queue.jobs(tenant_id) == [
        (
            INGESTION_QUEUE,
            INGEST_DOCUMENT_TASK,
            -position,
            lock,
            "mutex",
            {"tenant_id": str(tenant_id), "document_id": str(document.id)},
            "todo",
        )
        for position, document in enumerate((first, second))
    ]


def test_sin_confirmar_no_hay_documento_ni_tarea(queue, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    document = new_document(tenant_id)

    async def abandoned() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.documents.add(document)
            await uow.ingestion_queue.enqueue(tenant_id, document.id)
            # Sin commit: la unidad de trabajo deshace al salir.

    asyncio.run(abandoned())

    assert queue.jobs(tenant_id) == []
    assert (
        run_sql(
            queue.database,
            OWNER_ROLE,
            "SELECT id FROM source_documents WHERE id = :d",
            {"d": document.id},
        )
        == []
    )


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_no_se_encola_trabajo_de_otra_cuenta(app_factory):
    mine = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))

    async def enqueue_foreign() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(mine)
            await uow.ingestion_queue.enqueue(other, new_document(other).id)

    with pytest.raises(TenantMismatchError):
        asyncio.run(enqueue_foreign())


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_cada_tarea_trabaja_en_su_cuenta_y_no_ve_las_demas(queue, app_factory):
    mine = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))
    my_document = queue.import_pdf(mine)
    other_document = queue.import_pdf(other)
    # Un documento de otra cuenta sin tarea propia, y una tarea de mi cuenta
    # que lo apunta (un id adivinado o filtrado): la tarea no lo ve.
    target = asyncio.run(add_document(app_factory, new_document(other)))

    async def forge() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(mine)
            await uow.ingestion_queue.enqueue(mine, target.id)
            await uow.commit()

    asyncio.run(forge())

    queue.run_worker()

    assert queue.status(mine, my_document.id) == ("read", None)
    assert queue.status(other, other_document.id) == ("read", None)
    assert queue.status(other, target.id) == ("uploaded", None)
    assert sorted(map(str, queue.interpreter.seen)) == sorted(
        map(str, [(mine, my_document.id), (other, other_document.id)])
    )
    # Las tareas que terminan bien se borran de la cola.
    assert queue.jobs(mine) == []
    assert queue.jobs(other) == []


@pytest.mark.req("RN-10")
def test_una_tarea_sin_cuenta_falla_sin_reintentos(queue):
    lock = f"cuenta:sin-cuenta-{uuid4()}"
    run_sql(
        queue.database,
        OWNER_ROLE,
        "SELECT procrastinate.procrastinate_defer_jobs_v2(ARRAY[ROW(:q, :task, 0, :lock, NULL, "
        "CAST(:args AS jsonb), NULL, 'mutex')::procrastinate.procrastinate_job_to_defer_v2])",
        {
            "q": INGESTION_QUEUE,
            "task": INGEST_DOCUMENT_TASK,
            "lock": lock,
            "args": json.dumps({"document_id": str(uuid4())}),
        },
    )

    queue.run_worker()

    rows = run_sql(
        queue.database,
        OWNER_ROLE,
        "SELECT status::text, attempts FROM procrastinate.procrastinate_jobs WHERE lock = :lock",
        {"lock": lock},
    )
    assert [tuple(row) for row in rows] == [("failed", 1)]


def test_una_cuenta_con_muchos_pdf_no_acapara_la_cola(queue, app_factory):
    busy = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))
    busy_documents = [queue.import_pdf(busy) for _ in range(6)]
    late = queue.import_pdf(other)

    queue.run_worker()

    order = [document_id for _, document_id in queue.interpreter.seen]
    assert set(order) == {late.id, *(document.id for document in busy_documents)}
    # Llegó la última, pero pasa por delante de las cinco que quedaban de la otra cuenta.
    assert order.index(late.id) <= 1, order


def test_un_pdf_que_falla_queda_con_su_motivo_y_no_detiene_la_cola(queue, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    broken = queue.import_pdf(tenant_id, b"%PDF-1.7 " + ENCRYPTED_MARK)
    fine = queue.import_pdf(tenant_id)

    queue.run_worker()

    assert queue.status(tenant_id, broken.id) == ("failed", FailureReason.ENCRYPTED.value)
    assert queue.status(tenant_id, fine.id) == ("read", None)

    async def progress():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.documents.progress([broken.id])

    [shown] = asyncio.run(progress())
    assert shown.status is DocumentStatus.FAILED
    assert shown.failure is FailureReason.ENCRYPTED


def test_lo_encolado_con_el_worker_parado_se_procesa_al_volver(queue, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    documents = [queue.import_pdf(tenant_id) for _ in range(3)]
    assert [job[-1] for job in queue.jobs(tenant_id)] == ["todo"] * 3

    queue.run_worker()

    assert [queue.status(tenant_id, d.id) for d in documents] == [("read", None)] * 3


def _die_holding(queue: Queue, lock: str) -> None:
    """Un worker coge la tarea y muere: se queda en «doing» y su latido envejece."""
    [(worker_id,)] = run_sql(
        queue.database, OWNER_ROLE, "SELECT procrastinate.procrastinate_register_worker_v1()"
    )
    run_sql(
        queue.database,
        OWNER_ROLE,
        "UPDATE procrastinate.procrastinate_jobs SET status = 'doing', worker_id = :w "
        "WHERE lock = :lock",
        {"w": worker_id, "lock": lock},
    )
    run_sql(
        queue.database,
        OWNER_ROLE,
        "UPDATE procrastinate.procrastinate_workers "
        "SET last_heartbeat = now() - interval '1 hour' WHERE id = :w",
        {"w": worker_id},
    )


def _maintenance(queue: Queue, ingest: object | None = None) -> None:
    """Una vuelta de la tarea periódica que revisa las atascadas."""

    async def run() -> None:
        app = queue.app()
        async with app.open_async():
            context = SimpleNamespace(
                app=app,
                additional_context={INGEST_CONTEXT_KEY: ingest or queue.ingest()},
            )
            await retry_stalled_jobs(context, 0)  # type: ignore[arg-type]

    _run(run())


def _stalls(queue: Queue, lock: str) -> list[tuple[Any, ...]]:
    return [
        tuple(row)
        for row in run_sql(
            queue.database,
            OWNER_ROLE,
            "SELECT s.stalls FROM procrastinate.kapataz_stalled_jobs s "
            "JOIN procrastinate.procrastinate_jobs j ON j.id = s.job_id WHERE j.lock = :lock",
            {"lock": lock},
        )
    ]


def test_la_tarea_de_un_worker_muerto_a_mitad_se_vuelve_a_encolar(queue, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    document = queue.import_pdf(tenant_id)
    lock = f"cuenta:{tenant_id}"
    _die_holding(queue, lock)

    _maintenance(queue)
    assert [job[-1] for job in queue.jobs(tenant_id)] == ["todo"]
    assert _stalls(queue, lock) == [(1,)]

    queue.run_worker()

    assert queue.status(tenant_id, document.id) == ("read", None)
    # La tarea terminó bien y se borró, y su contador con ella.
    assert _stalls(queue, lock) == []


@pytest.mark.req("RNF-08")
def test_una_tarea_que_siempre_tumba_al_worker_deja_de_reencolarse(
    queue, app_factory, captured_logs
):
    # S5-01: sin tope, una tarea que siempre mata al worker (por falta de
    # memoria, por ejemplo) volvería a la cola sin fin y pararía la de todas
    # las cuentas.
    tenant_id = asyncio.run(create_account(app_factory))
    document = queue.import_pdf(tenant_id)
    lock = f"cuenta:{tenant_id}"

    for stalls in range(1, MAX_STALLED_REQUEUES + 1):
        _die_holding(queue, lock)
        _maintenance(queue)
        assert [job[-1] for job in queue.jobs(tenant_id)] == ["todo"]
        assert _stalls(queue, lock) == [(stalls,)]

    _die_holding(queue, lock)
    _maintenance(queue)

    assert [job[-1] for job in queue.jobs(tenant_id)] == ["failed"]
    # El documento queda fallido, visible para el usuario, como cualquier
    # fallo de la ingesta; puede reintentarlo a mano.
    assert queue.status(tenant_id, document.id) == ("failed", FailureReason.INTERNAL.value)
    # Una vuelta más no lo toca: ya no está atascada.
    _maintenance(queue)
    assert [job[-1] for job in queue.jobs(tenant_id)] == ["failed"]
    events = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    [abandoned] = [event for event in events if event["event"] == "tarea_atascada_abandonada"]
    assert abandoned["motivo"] == "tope_de_reencolados"
    assert abandoned["reencolados"] == MAX_STALLED_REQUEUES
    assert "Factura.pdf" not in captured_logs.getvalue()


@pytest.mark.req("RF-IN-10")
@pytest.mark.req("RF-IN-07")
def test_unas_fotos_que_tumban_al_worker_no_se_quedan_en_disco_y_se_pueden_volver_a_subir(
    queue, app_factory
):
    # S9b-01 y S9b-02: el fallo llega por fuera de la conversión, y las fotos
    # llevan la ubicación GPS del móvil.
    tenant_id = asyncio.run(create_account(app_factory))
    photos = [b"\xff\xd8\xff" + uuid4().bytes]
    document = asyncio.run(queue.importer.execute_photos(tenant_id, photos))
    key = photos_file_key(document)
    lock = f"cuenta:{tenant_id}"
    for _ in range(MAX_STALLED_REQUEUES + 1):
        assert asyncio.run(queue.storage.exists(key))
        _die_holding(queue, lock)
        _maintenance(queue)

    assert queue.status(tenant_id, document.id) == ("failed", FailureReason.PHOTO_INVALID.value)
    assert not asyncio.run(queue.storage.exists(key))

    again = asyncio.run(queue.importer.execute_photos(tenant_id, photos))
    assert again.id == document.id
    assert queue.status(tenant_id, document.id) == ("uploaded", None)

    queue.run_worker()

    assert queue.status(tenant_id, document.id) == ("read", None)
    assert not asyncio.run(queue.storage.exists(key))
    assert asyncio.run(queue.storage.exists(source_file_key(document)))


@pytest.mark.req("RF-IN-07")
def test_dos_subidas_a_la_vez_de_unas_fotos_que_fallaron_lo_reactivan_una_vez(queue, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    photos = [b"\xff\xd8\xff" + uuid4().bytes]
    document = asyncio.run(queue.importer.execute_photos(tenant_id, photos))
    asyncio.run(queue.ingest().record_failure(tenant_id, document.id, FailureReason.PHOTO_INVALID))
    jobs = len(queue.jobs(tenant_id))

    async def both() -> list[object]:
        return await asyncio.gather(
            queue.importer.execute_photos(tenant_id, photos),
            queue.importer.execute_photos(tenant_id, photos),
            return_exceptions=True,
        )

    results = asyncio.run(both())

    [restarted] = [result for result in results if not isinstance(result, BaseException)]
    [duplicate] = [result for result in results if isinstance(result, BaseException)]
    assert restarted.id == document.id  # type: ignore[attr-defined]
    assert isinstance(duplicate, DuplicateDocumentError)
    assert queue.status(tenant_id, document.id) == ("uploaded", None)
    assert len(queue.jobs(tenant_id)) == jobs + 1
    assert asyncio.run(queue.storage.exists(photos_file_key(document)))


class _RecordsFailures:
    """La ingesta del contexto, para ver si se le pide marcar un documento como fallido."""

    def __init__(self) -> None:
        self.failures: list[tuple[object, object, object]] = []

    async def record_failure(self, tenant_id, document_id, reason):
        self.failures.append((tenant_id, document_id, reason))
        raise AssertionError("un indexado abandonado no marca el documento")


@pytest.mark.req("RNF-08")
@pytest.mark.req("RF-CO-04")
def test_un_indexado_que_siempre_tumba_al_worker_falla_sin_tocar_el_documento(
    queue, app_factory, captured_logs
):
    # S5-01 con la otra cola que comparte el cerrojo de la cuenta: el indexado
    # también tiene tope, y al abandonarlo la tarea queda fallida sin
    # record_failure. El documento ya estaba aprobado: sigue aprobado, y la
    # orden de reindexado lo completa.
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    document, _ = asyncio.run(add_approved(app_factory, tenant_id, customer_id))

    async def enqueue() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.indexing_queue.enqueue(tenant_id, document.id)
            await uow.commit()

    asyncio.run(enqueue())
    lock = f"cuenta:{tenant_id}"
    [(queue_name, task_name, *_)] = queue.jobs(tenant_id)
    assert (queue_name, task_name) == (INDEXING_QUEUE, INDEX_DOCUMENT_TASK)
    ingest = _RecordsFailures()

    for stalls in range(1, MAX_STALLED_REQUEUES + 1):
        _die_holding(queue, lock)
        _maintenance(queue, ingest)
        assert [job[-1] for job in queue.jobs(tenant_id)] == ["todo"]
        assert _stalls(queue, lock) == [(stalls,)]

    _die_holding(queue, lock)
    _maintenance(queue, ingest)

    assert [job[-1] for job in queue.jobs(tenant_id)] == ["failed"]
    assert ingest.failures == []
    assert queue.status(tenant_id, document.id) == ("approved", None)
    events = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    [abandoned] = [event for event in events if event["event"] == "tarea_atascada_abandonada"]
    assert (abandoned["task"], abandoned["motivo"]) == (INDEX_DOCUMENT_TASK, "tope_de_reencolados")
    assert not [event for event in events if event["event"] == "ingesta_abandonada"]
    assert not [event for event in events if event["event"] == "tarea_atascada_sin_resolver"]
