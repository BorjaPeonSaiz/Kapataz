"""La tarea de indexado del worker (cola «indexado», ADR-007, ADR-026).

Con el conector en memoria de procrastinate y la unidad de trabajo en memoria.
La tarea solo recibe identificadores, fija la cuenta y registra conteos, nunca
el texto de un fragmento (ADR-015).
"""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest
from procrastinate.testing import InMemoryConnector

from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.queue.sql_queue import (
    INDEX_DOCUMENT_TASK,
    INDEX_QUOTE_TASK,
    INDEXING_QUEUE,
)
from kapataz.infrastructure.queue.worker_app import (
    WORKER_QUEUES,
    build_procrastinate_app,
    run_worker,
)
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import add_approved
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.quote_support import add_quote

pytestmark = pytest.mark.req("RF-CO-04")


class _AliveProbe:
    async def ping(self) -> bool:
        return True


def _run(
    factory,
    index,
    tmp_path: Path,
    jobs: list[dict[str, str]],
    *,
    task: str = INDEX_DOCUMENT_TASK,
    index_quote: IndexQuote | None = None,
) -> dict[int, str]:
    """Encola ``jobs`` de indexado, vacía la cola y devuelve el estado de las que quedan.

    El worker borra las que terminan bien (``delete_jobs="successful"``): una
    tarea que ha ido bien ya no está.
    """
    ingest = IngestDocument(
        factory,
        MemoryFileStorage(),
        ReadDocumentText(FakePdfText(), FakeOcr()),
        PendingInterpreter(),
        photos=FakePhotoConverter(),
    )
    app = build_procrastinate_app("postgresql://kapataz@localhost/kapataz")

    async def scenario() -> dict[int, str]:
        connector = InMemoryConnector()
        with app.replace_connector(connector) as memory_app:
            for args in jobs:
                await memory_app.configure_task(task).defer_async(**args)
            await run_worker(
                memory_app,
                ingest,
                _AliveProbe(),
                heartbeat_path=tmp_path / "latido",
                wait=False,
                install_signal_handlers=False,
                index=index,
                index_quote=index_quote,
            )
        return {
            job_id: job["status"]
            for job_id, job in connector.jobs.items()
            if job["task_name"] == task
        }

    return asyncio.run(scenario())


def test_el_worker_escucha_la_cola_de_indexado():
    assert INDEXING_QUEUE in WORKER_QUEUES


def test_la_tarea_indexa_el_documento_y_registra_solo_conteos(tmp_path, captured_logs):
    factory = MemoryUnitOfWorkFactory()
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))
    index = IndexHistoricalDocument(factory, FakeEmbeddings())

    statuses = _run(
        factory,
        index,
        tmp_path,
        [{"tenant_id": str(tenant_id), "document_id": str(document.id)}],
    )

    assert statuses == {}
    stored = factory.state.search_index[historical.id]
    events = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    [done] = [event for event in events if event["event"] == "indexado_terminado"]
    assert done["estado"] == "indexado"
    assert done["fragmentos"] == len(stored.chunks)
    assert done["con_vectores"] is True
    assert (done["tenant_id"], done["document_id"]) == (str(tenant_id), str(document.id))
    logged = captured_logs.getvalue()
    assert not [chunk.text for chunk in stored.chunks if chunk.text in logged]


@pytest.mark.req("RNF-08")
def test_con_el_modelo_caido_indexa_el_texto_y_lo_avisa(tmp_path, captured_logs):
    factory = MemoryUnitOfWorkFactory()
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))
    index = IndexHistoricalDocument(factory, FakeEmbeddings(available=False))

    statuses = _run(
        factory,
        index,
        tmp_path,
        [{"tenant_id": str(tenant_id), "document_id": str(document.id)}],
    )

    assert statuses == {}
    assert factory.state.search_index[historical.id].vectors is None
    events = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    [warning] = [event for event in events if event["event"] == "indexado_sin_vectores"]
    assert warning["motivo"] == "EmbeddingModelUnavailableError"


@pytest.mark.req("RN-10")
@pytest.mark.parametrize(
    "args",
    [
        {"tenant_id": "no-es-un-uuid", "document_id": str(uuid4())},
        {"document_id": str(uuid4())},
    ],
    ids=["cuenta-no-valida", "sin-cuenta"],
)
def test_una_tarea_sin_cuenta_valida_se_rechaza_sin_tocar_nada(tmp_path, args):
    factory = MemoryUnitOfWorkFactory()

    statuses = _run(factory, IndexHistoricalDocument(factory, FakeEmbeddings()), tmp_path, [args])

    assert list(statuses.values()) == ["failed"]
    assert factory.state.search_index == {}


def test_sin_indexado_configurado_la_tarea_falla(tmp_path):
    factory = MemoryUnitOfWorkFactory()

    statuses = _run(
        factory, None, tmp_path, [{"tenant_id": str(uuid4()), "document_id": str(uuid4())}]
    )

    # Falla y espera su reintento: no se da por hecha.
    assert list(statuses.values()) == ["todo"]


# ------------------------------------------------------------ presupuestos de la app


@pytest.mark.req("RF-PR-02")
def test_la_tarea_indexa_el_presupuesto_enviado_y_registra_solo_conteos(tmp_path, captured_logs):
    factory = MemoryUnitOfWorkFactory()
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SEED_AT))

    statuses = _run(
        factory,
        None,
        tmp_path,
        [{"tenant_id": str(tenant_id), "quote_id": str(quote.id)}],
        task=INDEX_QUOTE_TASK,
        index_quote=IndexQuote(factory, FakeEmbeddings()),
    )

    assert statuses == {}
    stored = factory.state.search_index[quote.id]
    logged = captured_logs.getvalue()
    events = [json.loads(line) for line in logged.splitlines()]
    [done] = [event for event in events if event["event"] == "indexado_terminado"]
    assert (done["use_case"], done["estado"]) == ("IndexQuote", "indexado")
    assert done["fragmentos"] == len(stored.chunks)
    assert (done["tenant_id"], done["quote_id"]) == (str(tenant_id), str(quote.id))
    assert not [chunk.text for chunk in stored.chunks if chunk.text in logged]


@pytest.mark.req("RN-10")
@pytest.mark.parametrize(
    "args",
    [{"tenant_id": "no-es-un-uuid", "quote_id": str(uuid4())}, {"quote_id": str(uuid4())}],
    ids=["cuenta-no-valida", "sin-cuenta"],
)
def test_un_presupuesto_sin_cuenta_valida_se_rechaza(tmp_path, args):
    factory = MemoryUnitOfWorkFactory()

    statuses = _run(
        factory,
        None,
        tmp_path,
        [args],
        task=INDEX_QUOTE_TASK,
        index_quote=IndexQuote(factory, FakeEmbeddings()),
    )

    assert list(statuses.values()) == ["failed"]
    assert factory.state.search_index == {}
