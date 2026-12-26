"""Los presupuestos enviados con la app, en la búsqueda, contra PostgreSQL (migración 0020).

- Enviar encola ``kapataz.index_quote`` en la misma transacción, con solo
  identificadores, y un worker real lo procesa.
- Solo se encuentra la última versión enviada: ni un borrador ni una versión
  nueva sin enviar.
- El envío de otra versión y el indexado se esperan: nunca quedan los
  fragmentos de una versión anterior a la última enviada.
- Salen citables (id, número y estado), solo en su cuenta (RN-10) y marcados si
  el cliente viene de un documento sospechoso (S6-06).
"""

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from kapataz.application.ports.search import SearchOrigin, SearchQuery, SearchResult
from kapataz.application.search.chunking import chunk_quote
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.quotes.send_quote import SendQuote
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import Quote, QuoteStatus
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.queue.sql_queue import INDEX_QUOTE_TASK, INDEXING_QUEUE
from kapataz.infrastructure.queue.worker_app import (
    build_procrastinate_app,
    procrastinate_conninfo,
    run_worker,
)
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import add_account_user, add_customer, create_account
from tests.documents_support import add_approved
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt, run_transaction
from tests.quote_support import add_quote, draft_version, quote_line
from tests.search_support import INSERT_CHUNK
from tests.unit.domain.billing_factories import SENT_PARTIES

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RF-PR-02")]

SENT_AT = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)
# Lo que tarda como mucho en notarse que una transacción espera a otra.
BLOCKED_FOR = 0.5


@pytest.fixture
def account(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    return tenant_id, asyncio.run(add_customer(app_factory, tenant_id))


@pytest.fixture
def user_id(app_factory, account):
    return asyncio.run(add_account_user(app_factory, account[0]))


def _version(concept: str, price: str = "24.50"):
    return draft_version(1, quote_line(price, description=concept), subject="Reforma de baño")


def _sent(app_factory, account, concept: str = "Plato de ducha", *, sequence: int = 1) -> Quote:
    return asyncio.run(
        add_quote(
            app_factory, *account, sequence=sequence, sent_at=SENT_AT, version=_version(concept)
        )
    )


def _index(app_factory, tenant_id: TenantId, quote_id: QuoteId):
    return asyncio.run(IndexQuote(app_factory, FakeEmbeddings()).execute(tenant_id, quote_id))


async def _revise(app_factory, tenant_id: TenantId, quote_id: QuoteId, concept: str) -> Quote:
    async with app_factory() as uow:
        await uow.set_tenant(tenant_id)
        quote = await uow.quotes.get(quote_id)
        assert quote is not None
        version = draft_version(
            quote.revision_number, quote_line("80.00", description=concept), created_at=SENT_AT
        )
        saved = await uow.quotes.save(quote.revise(version))
        await uow.commit()
    return saved


def _sender(app_factory, at: datetime = LATER) -> SendQuote:
    return SendQuote(app_factory, FrozenClock(at), FakeSubscriptions())


def _search(database, tenant_id, text: str, embeddings=None) -> SearchResult:
    async def run() -> SearchResult:
        engine = database.engine(APP_ROLE)
        try:
            search = HybridPostgresSearch(engine, embeddings)
            return await search.search(tenant_id, SearchQuery(text=text))
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _indexed_versions(database, tenant_id) -> set[object]:
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT DISTINCT quote_version_id FROM chunks WHERE tenant_id = :t",
        {"t": tenant_id},
    )
    return {row[0] for row in rows}


# ------------------------------------------------------------ encontrarlo


@pytest.mark.req("RF-CO-03")
def test_un_presupuesto_enviado_se_encuentra_con_lo_que_hace_falta_para_citarlo(
    database, app_factory, account
):
    tenant_id, customer_id = account
    quote = _sent(app_factory, account)
    assert _index(app_factory, tenant_id, quote.id).with_vectors is True

    [hit] = _search(database, tenant_id, "plato de ducha", FakeEmbeddings()).hits

    assert (hit.origin, hit.document_id) == (SearchOrigin.APP_QUOTE, quote.id)
    assert (hit.quote_number, hit.quote_status) == (str(quote.number), QuoteStatus.SENT)
    assert (hit.customer_id, hit.issue_date) == (customer_id, date(2026, 11, 20))
    assert (hit.text_rank, hit.vector_rank, hit.suspicious) == (1, 1, False)
    # 12 × 24,50, calculado por el dominio y guardado en céntimos.
    assert {chunk.amount for chunk in hit.chunks} == {Money.of("294.00")}


def test_compite_con_el_historico_en_la_misma_busqueda(database, app_factory, account):
    tenant_id, _ = account
    document, historical = asyncio.run(add_approved(app_factory, *account))
    index = IndexHistoricalDocument(app_factory, FakeEmbeddings())
    asyncio.run(index.execute(tenant_id, document.id))
    concept = historical.lines[0].description
    quote = _sent(app_factory, account, concept)
    _index(app_factory, tenant_id, quote.id)

    hits = _search(database, tenant_id, concept, FakeEmbeddings()).hits

    assert {(hit.origin, hit.document_id) for hit in hits} == {
        (SearchOrigin.HISTORICAL, document.id),
        (SearchOrigin.APP_QUOTE, quote.id),
    }
    [imported] = [hit for hit in hits if hit.origin is SearchOrigin.HISTORICAL]
    assert (imported.quote_number, imported.quote_status) == (None, None)


def test_solo_cuenta_la_ultima_version_enviada(database, app_factory, account, user_id):
    tenant_id, _ = account
    quote = _sent(app_factory, account, "Plato de ducha")
    _index(app_factory, tenant_id, quote.id)
    draft = asyncio.run(_revise(app_factory, tenant_id, quote.id, "Mampara de cristal"))

    # Con la versión 2 sin enviar, sigue la 1.
    _index(app_factory, tenant_id, quote.id)
    assert _indexed_versions(database, tenant_id) == {quote.current_version.id}
    assert _search(database, tenant_id, "mampara").hits == ()

    asyncio.run(_sender(app_factory).execute(tenant_id, user_id, quote.id, draft.lock_version))
    _index(app_factory, tenant_id, quote.id)

    assert _indexed_versions(database, tenant_id) == {draft.current_version.id}
    assert _search(database, tenant_id, "ducha").hits == ()
    [hit] = _search(database, tenant_id, "mampara").hits
    assert (hit.document_id, hit.issue_date) == (quote.id, date(2026, 11, 25))


def test_un_borrador_no_se_encuentra(database, app_factory, account):
    tenant_id, _ = account
    quote = asyncio.run(add_quote(app_factory, *account, version=_version("Plato de ducha")))

    assert _index(app_factory, tenant_id, quote.id).status is IndexingStatus.NOT_SENT
    assert _search(database, tenant_id, "ducha").hits == ()


@pytest.mark.req("RN-10")
@pytest.mark.owasp("LLM08")
def test_el_presupuesto_de_otra_cuenta_ni_se_encuentra_ni_se_indexa(database, app_factory, account):
    tenant_id, _ = account
    quote = _sent(app_factory, account)
    _index(app_factory, tenant_id, quote.id)
    other = asyncio.run(create_account(app_factory))
    customer = asyncio.run(add_customer(app_factory, other))

    assert _search(database, other, "plato de ducha", FakeEmbeddings()).hits == ()
    assert _index(app_factory, other, quote.id).status is IndexingStatus.NOT_SENT
    # Ni con SQL: la versión es de otra cuenta.
    borrowed = _chunk_row(other, customer, quote.current_version.id)
    rejected = attempt(database, APP_ROLE, [(INSERT_CHUNK, borrowed)], tenant_id=other)
    assert rejected is not None
    assert 'foreign key constraint "fk_chunks_quote_version"' in rejected.message


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("LLM01")
def test_si_el_cliente_viene_de_un_documento_sospechoso_el_resultado_lo_dice(
    database, app_factory, account
):
    tenant_id, _ = account
    quote = _sent(app_factory, account)
    _index(app_factory, tenant_id, quote.id)
    document, _ = asyncio.run(add_approved(app_factory, *account))
    assert _search(database, tenant_id, "plato de ducha").hits[0].suspicious is False

    run_transaction(
        database,
        OWNER_ROLE,
        [
            (
                (
                    "UPDATE source_documents SET suspicious_content = "
                    'CAST(\'[{"source": "metadata"}]\' AS jsonb) WHERE id = :d'
                ),
                {"d": document.id},
            )
        ],
    )

    [hit] = _search(database, tenant_id, "plato de ducha").hits
    assert (hit.document_id, hit.suspicious) == (quote.id, True)


# ------------------------------------------------------------ concurrencia con el envío


def test_el_envio_espera_al_indexado(app_factory, database, account, user_id):
    tenant_id, customer_id = account
    quote = _sent(app_factory, account)
    draft = asyncio.run(_revise(app_factory, tenant_id, quote.id, "Mampara"))

    async def scenario() -> bool:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            customer = await uow.customers.get(customer_id)
            assert customer is not None
            assert await uow.search_index.lock_quote(quote.id) == quote.current_version.id
            sending = asyncio.create_task(
                _sender(app_factory).execute(tenant_id, user_id, quote.id, draft.lock_version)
            )
            await asyncio.sleep(BLOCKED_FOR)
            waited = not sending.done()
            chunks = chunk_quote(quote, quote.current_version, customer)
            await uow.search_index.replace_quote(quote.id, chunks, vectors=None, model=None)
            await uow.commit()
        await sending
        return waited

    assert asyncio.run(scenario()), "El envío no ha esperado al FOR SHARE del indexado."
    # El envío ha encolado el suyo, que sustituye lo escrito.
    _index(app_factory, tenant_id, quote.id)
    assert _indexed_versions(database, tenant_id) == {draft.current_version.id}


def test_el_bloqueo_que_espera_a_un_envio_ve_la_version_enviada(app_factory, account):
    tenant_id, _ = account
    quote = _sent(app_factory, account)
    draft = asyncio.run(_revise(app_factory, tenant_id, quote.id, "Mampara"))

    async def lock():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.search_index.lock_quote(quote.id)

    async def scenario():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.quotes.save(draft.send(clock=FrozenClock(LATER), parties=SENT_PARTIES))
            locking = asyncio.create_task(lock())
            await asyncio.sleep(BLOCKED_FOR)
            waited = not locking.done()
            await uow.commit()
        return waited, await locking

    waited, locked = asyncio.run(scenario())

    assert waited, "El indexado no ha esperado al envío."
    assert locked == draft.current_version.id


# ------------------------------------------------------------ enviar encola, el worker indexa


class _AliveProbe:
    async def ping(self) -> bool:
        return True


def _app(database):
    url = database.urls[APP_ROLE].render_as_string(hide_password=False)
    options = f"-c role={APP_ROLE}" if database.set_role else ""
    return build_procrastinate_app(procrastinate_conninfo(url), connection_options=options)


def test_enviar_encola_y_el_worker_indexa(database, app_factory, account, user_id, tmp_path: Path):
    tenant_id, _ = account
    draft = asyncio.run(add_quote(app_factory, *account, version=_version("Plato de ducha")))

    asyncio.run(_sender(app_factory).execute(tenant_id, user_id, draft.id, draft.lock_version))

    jobs = (
        "SELECT queue_name, task_name, args, status FROM procrastinate.procrastinate_jobs "
        "WHERE args->>'quote_id' = :q"
    )
    [(queue, task, args, status)] = run_sql(database, OWNER_ROLE, jobs, {"q": str(draft.id)})
    assert (queue, task, status) == (INDEXING_QUEUE, INDEX_QUOTE_TASK, "todo")
    # Solo identificadores (ADR-015).
    args = args if isinstance(args, dict) else json.loads(args)
    assert args == {"tenant_id": str(tenant_id), "quote_id": str(draft.id)}

    ingest = IngestDocument(
        app_factory,
        LocalFileStorage(tmp_path),
        ReadDocumentText(FakePdfText(), FakeOcr()),
        PendingInterpreter(),
        photos=FakePhotoConverter(),
    )
    asyncio.run(
        run_worker(
            _app(database),
            ingest,
            _AliveProbe(),
            heartbeat_path=tmp_path / "latido",
            wait=False,
            install_signal_handlers=False,
            index=IndexHistoricalDocument(app_factory, FakeEmbeddings()),
            index_quote=IndexQuote(app_factory, FakeEmbeddings()),
        ),
        loop_factory=asyncio.SelectorEventLoop,
    )

    assert run_sql(database, OWNER_ROLE, jobs, {"q": str(draft.id)}) == []
    [hit] = _search(database, tenant_id, "plato de ducha").hits
    assert hit.document_id == draft.id


# ------------------------------------------------------------ la tabla


def _chunk_row(tenant_id, customer_id, version_id, **changes):
    return {
        "id": uuid4(),
        "tenant_id": tenant_id,
        "historical_invoice_id": None,
        "historical_quote_id": None,
        "quote_version_id": version_id,
        "document_kind": "presupuesto",
        "chunk_kind": "document",
        "line_position": None,
        "customer_id": customer_id,
        "issue_date": date(2026, 11, 20),
        "amount": 29400,
        "content": "Reforma de baño",
        **changes,
    }


def test_un_fragmento_de_presupuesto_no_es_tambien_del_historico_ni_factura_ni_se_repite(
    database, app_factory, account
):
    tenant_id, customer_id = account
    version_id = _sent(app_factory, account).current_version.id
    _, historical = asyncio.run(add_approved(app_factory, *account))
    row = _chunk_row(tenant_id, customer_id, version_id)
    cases = {
        "ck_chunks_one_document": [
            {**row, "historical_invoice_id": historical.id, "document_kind": "factura"}
        ],
        "ck_chunks_document_kind": [{**row, "document_kind": "factura"}],
        "uq_chunks_position": [row, {**row, "id": uuid4()}],
    }

    assert attempt(database, APP_ROLE, [(INSERT_CHUNK, row)], tenant_id=tenant_id) is None
    for constraint, rows in cases.items():
        rejected = attempt(
            database, APP_ROLE, [(INSERT_CHUNK, r) for r in rows], tenant_id=tenant_id
        )
        assert rejected is not None, constraint
        assert constraint in rejected.message, rejected
