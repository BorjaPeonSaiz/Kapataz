"""Ni la consulta ni el contenido de un fragmento salen en logs ni en representaciones (LLM08).

El índice guarda texto de los documentos del usuario y la consulta puede
llevar el nombre de un cliente o una dirección. Nada de eso va a los logs
(ADR-015) ni al ``repr`` de los objetos que los llevan, que acaba en una traza.

Lo que ya estaba cubierto y no se repite aquí:

- la búsqueda que cae a solo texto registra el motivo sin la consulta
  (``tests/integration/search/test_busqueda_hibrida.py``; la variante con la
  consulta en el mensaje del error está en
  ``tests/integration/search/test_llm08_busqueda.py``);
- el indexado que termina bien registra solo conteos
  (``tests/unit/infrastructure/test_indexado_worker.py``);
- el ``repr`` de ``Chunk`` (``tests/unit/application/search/test_troceado.py``);
- el error de ``LocalEmbeddings`` sin el texto
  (``tests/security/test_llm03_huella_modelos_embeddings.py``, que ahora mira
  también los logs).

Aquí, los caminos de error del indexado en el worker, con un modelo de
embeddings que mete el texto en el mensaje de su excepción, y el ``repr`` de la
consulta y de los resultados.
"""

import asyncio
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from procrastinate.testing import InMemoryConnector

from kapataz.application.ports.embeddings import EmbeddingError, Vector
from kapataz.application.ports.search import (
    ChunkKind,
    MatchedChunk,
    SearchFilters,
    SearchHit,
    SearchMode,
    SearchOrigin,
    SearchQuery,
    SearchResult,
)
from kapataz.application.search.chunking import chunk_historical
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.domain.billing.money import Money
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.queue.sql_queue import INDEX_DOCUMENT_TASK
from kapataz.infrastructure.queue.worker_app import build_procrastinate_app, run_worker
from tests.billing_support import add_customer, create_account
from tests.documents_support import add_approved
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.owasp("LLM08"), pytest.mark.owasp("A09")]

SECRET = "Calle Ficticia 17, Construcciones Ruiz"


class _LeakyEmbeddings(FakeEmbeddings):
    """Un modelo que falla y cita en su error lo que recibe: el peor adaptador posible."""

    def __init__(self, error: type[Exception]) -> None:
        super().__init__()
        self._error = error

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Vector, ...]:
        msg = f"no se pudo vectorizar: {' | '.join(texts)}"
        raise self._error(msg)

    async def embed_query(self, text: str) -> Vector:
        msg = f"no se pudo vectorizar: {text}"
        raise self._error(msg)


class _AliveProbe:
    async def ping(self) -> bool:
        return True


def _index_in_worker(index_with, tmp_path: Path) -> tuple[list[str], dict[int, str]]:
    """Aprueba un documento, pasa su indexado por el worker y da los textos y el estado."""
    factory = MemoryUnitOfWorkFactory()
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))
    texts = [chunk.text for chunk in chunk_historical(historical)]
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
            await memory_app.configure_task(INDEX_DOCUMENT_TASK).defer_async(
                tenant_id=str(tenant_id), document_id=str(document.id)
            )
            await run_worker(
                memory_app,
                ingest,
                _AliveProbe(),
                heartbeat_path=tmp_path / "latido",
                wait=False,
                install_signal_handlers=False,
                index=IndexHistoricalDocument(factory, index_with),
            )
        # Solo el indexado: las tareas periódicas del arranque no son de esta prueba.
        return {
            job_id: job["status"]
            for job_id, job in connector.jobs.items()
            if job["task_name"] == INDEX_DOCUMENT_TASK
        }

    return texts, asyncio.run(scenario())


def _assert_no_text(logged: str, texts: list[str]) -> None:
    assert texts
    assert [text for text in texts if text in logged] == []
    assert "no se pudo vectorizar" not in logged


def test_un_error_inesperado_del_indexado_registra_solo_su_tipo(tmp_path, captured_logs):
    texts, statuses = _index_in_worker(_LeakyEmbeddings(RuntimeError), tmp_path)

    # Falla y espera su reintento.
    assert list(statuses.values()) == ["todo"]
    logged = captured_logs.getvalue()
    assert '"error_type": "RuntimeError"' in logged
    _assert_no_text(logged, texts)


def test_un_modelo_que_falla_citando_el_texto_registra_solo_el_motivo(tmp_path, captured_logs):
    texts, statuses = _index_in_worker(_LeakyEmbeddings(EmbeddingError), tmp_path)

    # Se indexa solo el texto: la tarea termina bien y desaparece.
    assert statuses == {}
    logged = captured_logs.getvalue()
    assert '"motivo": "EmbeddingError"' in logged
    _assert_no_text(logged, texts)


def test_la_consulta_y_los_resultados_no_ensenan_el_texto_en_su_repr():
    query = SearchQuery(text=SECRET, filters=SearchFilters(kind=DocumentKind.QUOTE))
    matched = MatchedChunk(
        line_position=None,
        kind=ChunkKind.DOCUMENT,
        text=SECRET,
        amount=Money.of("10.00"),
        text_rank=1,
        vector_rank=None,
    )
    hit = SearchHit(
        document_id=SourceDocumentId(uuid4()),
        origin=SearchOrigin.HISTORICAL,
        document_kind=DocumentKind.QUOTE,
        customer_id=CustomerId(uuid4()),
        issue_date=date(2025, 3, 14),
        score=0.03,
        text_rank=1,
        vector_rank=None,
        chunks=(matched,),
    )
    result = SearchResult((hit,), SearchMode.HYBRID)

    for value in (query, matched, hit, result):
        assert "Ficticia" not in repr(value), type(value).__name__
        assert "Ruiz" not in str(value), type(value).__name__
