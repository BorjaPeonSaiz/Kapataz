"""Indexado contra PostgreSQL: escritura, concurrencia, worker y reindexado (ADR-007).

- Aprobar encola el indexado en la misma transacción, con solo identificadores.
- El indexado escribe los fragmentos (importe en céntimos) y un vector por
  fragmento con el modelo en uso; reindexar sustituye, no duplica.
- **Concurrencia con la exclusión (RN-08):** el indexado bloquea el histórico
  con ``FOR SHARE`` antes de escribir. Si la exclusión llega mientras tanto,
  espera y se lleva los fragmentos en cascada; si llega antes, el indexado ya
  no encuentra el histórico. En ningún orden quedan fragmentos de un excluido.
- Un worker real de procrastinate procesa la cola «indexado».
- La orden de reindexado recorre los aprobados de una cuenta.

psycopg (procrastinate) necesita ``SelectorEventLoop`` en Windows, como en
``tests/integration/documents/test_cola.py``.
"""

import asyncio
import json
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import pytest

import seed_demo
from kapataz import admin_cli
from kapataz.application.search.chunking import chunk_historical
from kapataz.application.use_cases.admin.create_courtesy_account import CreateCourtesyAccount
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.admin.remove_second_factor import RemoveSecondFactor
from kapataz.application.use_cases.admin.verify_billing_chain import VerifyBillingChain
from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.bootstrap import AdminContainer
from kapataz.domain.accounts.model import demo_tenant_id
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.review import ReviewReasonCode
from kapataz.infrastructure.clock import FrozenClock, SystemClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.persistence.money import money_to_cents
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.queue.sql_queue import INDEX_DOCUMENT_TASK, INDEXING_QUEUE
from kapataz.infrastructure.queue.worker_app import (
    build_procrastinate_app,
    procrastinate_conninfo,
    run_worker,
)
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import SEED_AT, add_account_user, create_account
from tests.documents_support import add_in_review
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.support import fast_hasher, make_settings

pytestmark = pytest.mark.req("RF-CO-04")

# Lo que tarda como mucho en notarse que una transacción espera a otra.
BLOCKED_FOR = 0.5

_CHUNKS = (
    "SELECT c.chunk_kind, c.line_position, c.amount, c.content, e.model, "
    "vector_dims(e.embedding) FROM chunks c "
    "LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id "
    "WHERE c.historical_invoice_id = :h OR c.historical_quote_id = :h "
    "ORDER BY c.line_position NULLS FIRST"
)


def _rows(database, historical) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in run_sql(database, OWNER_ROLE, _CHUNKS, {"h": historical.id})]


def _selector[T](coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


# ------------------------------------------------------------ escritura


@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_indexa_fragmentos_e_importes_en_centimos_con_un_vector_por_fragmento(
    database, app_factory, approve, kind
):
    document, historical = approve(kind)
    embeddings = FakeEmbeddings()

    result = asyncio.run(
        IndexHistoricalDocument(app_factory, embeddings).execute(historical.tenant_id, document.id)
    )

    expected = chunk_historical(historical)
    assert (result.status, result.chunks, result.with_vectors) == (
        IndexingStatus.INDEXED,
        len(expected),
        True,
    )
    assert _rows(database, historical) == [
        (
            chunk.kind.value,
            chunk.line_position,
            money_to_cents(chunk.amount),
            chunk.text,
            embeddings.model.id,
            embeddings.model.dimension,
        )
        for chunk in expected
    ]


def test_reindexar_sustituye_y_cambiar_de_modelo_deja_solo_el_nuevo(database, app_factory, approve):
    document, historical = approve()
    first = FakeEmbeddings(model_id="modelo/a@1", dimension=4)
    second = FakeEmbeddings(model_id="modelo/b@1", dimension=6)

    for embeddings in (first, first, second):
        asyncio.run(
            IndexHistoricalDocument(app_factory, embeddings).execute(
                historical.tenant_id, document.id
            )
        )

    rows = _rows(database, historical)
    assert len(rows) == len(chunk_historical(historical))
    assert {(row[4], row[5]) for row in rows} == {("modelo/b@1", 6)}


def test_sin_modelo_solo_el_texto(database, app_factory, approve):
    document, historical = approve()

    result = asyncio.run(
        IndexHistoricalDocument(app_factory, None).execute(historical.tenant_id, document.id)
    )

    assert result.with_vectors is False
    assert {(row[4], row[5]) for row in _rows(database, historical)} == {(None, None)}


# ------------------------------------------------------------ concurrencia con la exclusión


@pytest.mark.req("RN-08")
def test_la_exclusion_espera_al_indexado_y_se_lleva_sus_fragmentos(database, app_factory, approve):
    document, historical = approve()
    tenant_id = historical.tenant_id
    chunks = chunk_historical(historical)

    async def scenario() -> bool:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            assert await uow.search_index.lock_historical(document.id) == historical.id
            exclusion = asyncio.create_task(
                ExcludeDocument(app_factory, FakeSubscriptions()).execute(tenant_id, document.id)
            )
            await asyncio.sleep(BLOCKED_FOR)
            waited = not exclusion.done()
            await uow.search_index.replace_document(historical.id, chunks, vectors=None, model=None)
            await uow.commit()
        await exclusion
        return waited

    assert asyncio.run(scenario()), "La exclusión no ha esperado al FOR SHARE del indexado."
    assert _rows(database, historical) == []


@pytest.mark.req("RN-08")
def test_el_indexado_espera_a_la_exclusion_y_no_escribe_nada(database, app_factory, approve):
    document, historical = approve()
    tenant_id = historical.tenant_id
    index = IndexHistoricalDocument(app_factory, FakeEmbeddings())

    async def scenario():
        # La exclusión, a medias: el documento bloqueado y el histórico borrado, sin confirmar.
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.documents.get_for_update(document.id)
            assert current is not None
            await uow.historical.delete_for_document(document.id)
            await uow.documents.save(current.exclude())
            indexing = asyncio.create_task(index.execute(tenant_id, document.id))
            await asyncio.sleep(BLOCKED_FOR)
            waited = not indexing.done()
            await uow.commit()
        return waited, await indexing

    waited, result = asyncio.run(scenario())

    assert waited, "El indexado no ha esperado a la exclusión."
    assert result.status is IndexingStatus.NOT_APPROVED
    assert _rows(database, historical) == []


# ------------------------------------------------------------ aprobar encola, el worker indexa


def _app(database):
    url = database.urls[APP_ROLE].render_as_string(hide_password=False)
    options = f"-c role={APP_ROLE}" if database.set_role else ""
    return build_procrastinate_app(procrastinate_conninfo(url), connection_options=options)


def test_aprobar_encola_y_el_worker_indexa(database, app_factory, approve, tmp_path: Path):
    _, like = approve()
    tenant_id = like.tenant_id
    document = asyncio.run(add_in_review(app_factory, tenant_id))

    asyncio.run(
        ApproveDocument(app_factory, FrozenClock(SEED_AT), FakeSubscriptions()).execute(
            tenant_id,
            document.id,
            customer_id=like.customer_id,
            acknowledged=frozenset({ReviewReasonCode.POSSIBLE_DUPLICATE}),
        )
    )

    [job] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT queue_name, task_name, args, status FROM procrastinate.procrastinate_jobs "
        "WHERE args->>'document_id' = :d",
        {"d": str(document.id)},
    )
    queue, task, args, status = job
    assert (queue, task, status) == (INDEXING_QUEUE, INDEX_DOCUMENT_TASK, "todo")
    # Solo identificadores (ADR-015).
    args = args if isinstance(args, dict) else json.loads(args)
    assert args == {"tenant_id": str(tenant_id), "document_id": str(document.id)}

    embeddings = FakeEmbeddings()
    ingest = IngestDocument(
        app_factory,
        LocalFileStorage(tmp_path),
        ReadDocumentText(FakePdfText(), FakeOcr()),
        PendingInterpreter(),
        photos=FakePhotoConverter(),
    )
    _selector(
        run_worker(
            _app(database),
            ingest,
            _AliveProbe(),
            heartbeat_path=tmp_path / "latido",
            wait=False,
            install_signal_handlers=False,
            index=IndexHistoricalDocument(app_factory, embeddings),
        )
    )

    [historical_id] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT id FROM historical_invoices WHERE source_document_id = :d",
        {"d": document.id},
    )
    [[chunks]] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM chunks c JOIN chunk_embeddings e ON e.chunk_id = c.id "
        "WHERE c.historical_invoice_id = :h AND e.model = :m",
        {"h": historical_id[0], "m": embeddings.model.id},
    )
    assert chunks > 0
    assert run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM procrastinate.procrastinate_jobs WHERE args->>'document_id' = :d",
        {"d": str(document.id)},
    ) == [(0,)]


class _AliveProbe:
    async def ping(self) -> bool:
        return True


# ------------------------------------------------------------ reindexado de una cuenta


def test_reindexar_una_cuenta_recorre_sus_aprobados_y_no_toca_otra(database, app_factory, approve):
    _, invoice = approve()
    _, quote = approve(DocumentKind.QUOTE, like=invoice)
    _, foreign = approve()
    asyncio.run(add_in_review(app_factory, invoice.tenant_id))
    embeddings = FakeEmbeddings()
    index = IndexHistoricalDocument(app_factory, embeddings)

    report = asyncio.run(ReindexAccount(app_factory, index).execute(invoice.tenant_id))

    expected = len(chunk_historical(invoice)) + len(chunk_historical(quote))
    assert (report.documents, report.indexed, report.chunks, report.without_vectors) == (
        2,
        2,
        expected,
        0,
    )
    assert len(_rows(database, invoice)) + len(_rows(database, quote)) == expected
    assert _rows(database, foreign) == []


def test_la_orden_de_reindexado_contra_postgresql(
    database, app_factory, approve, monkeypatch, capsys
):
    _, historical = approve()

    def container_for_tests(_settings):
        engine = database.engine(APP_ROLE)
        factory = SqlAlchemyUnitOfWorkFactory(engine)
        index = IndexHistoricalDocument(factory, FakeEmbeddings())
        return AdminContainer(
            create_courtesy_account=CreateCourtesyAccount(factory, fast_hasher(), SystemClock()),
            reindex_account=ReindexAccount(factory, index),
            verify_billing_chain=VerifyBillingChain(factory, SystemClock()),
            remove_second_factor=RemoveSecondFactor(factory),
            engine=engine,
        )

    monkeypatch.setattr(admin_cli, "build_admin_container", container_for_tests)
    monkeypatch.setattr(admin_cli, "Settings", make_settings)
    monkeypatch.setattr(admin_cli, "configure_logging", lambda: None)

    code = admin_cli.main(["reindex", "--account-id", str(historical.tenant_id)])

    assert code == 0
    chunks = len(chunk_historical(historical))
    out = capsys.readouterr().out
    assert f"documentos=1 indexados=1 fragmentos={chunks} sin_vectores=0" in out
    assert len(_rows(database, historical)) == chunks


# ------------------------------------------------------------ seed_demo deja la demo indexada


@pytest.mark.req("RF-CF-04")
def test_seed_demo_deja_la_demo_indexada(database, app_factory, monkeypatch, tmp_path, capsys):
    tenant_id = asyncio.run(create_account(app_factory))
    asyncio.run(add_account_user(app_factory, tenant_id))
    monkeypatch.setattr(
        seed_demo,
        "open_database",
        lambda _settings: seed_demo.SqlDatabase(database.engine(APP_ROLE)),
    )
    monkeypatch.setattr(seed_demo, "open_storage", lambda _settings: LocalFileStorage(tmp_path))
    monkeypatch.setattr(seed_demo, "Settings", make_settings)
    monkeypatch.setattr(seed_demo, "configure_logging", lambda: None)

    code = seed_demo.main(["--account-id", str(tenant_id), "--trade", "electricista"])

    assert code == seed_demo.EXIT_OK
    demo = demo_tenant_id(tenant_id)
    [[approved]] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT count(*) FROM historical_invoices WHERE tenant_id = :t) "
        "+ (SELECT count(*) FROM historical_quotes WHERE tenant_id = :t)",
        {"t": demo},
    )
    [[indexed]] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(DISTINCT coalesce(historical_invoice_id, historical_quote_id)) "
        "FROM chunks WHERE tenant_id = :t",
        {"t": demo},
    )
    assert approved > 0
    assert indexed == approved
    # Y los presupuestos enviados de la app, con su última versión (Bloque 7).
    [[sent, quotes]] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT count(DISTINCT quote_id) FROM quote_versions "
        "WHERE tenant_id = :t AND sent_at IS NOT NULL), "
        "(SELECT count(DISTINCT quote_version_id) FROM chunks WHERE tenant_id = :t)",
        {"t": demo},
    )
    assert sent > 0
    assert quotes == sent
    assert f"indexados={approved + sent} " in capsys.readouterr().out
