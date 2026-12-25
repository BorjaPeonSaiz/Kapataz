"""Las facturas emitidas con la app, en la búsqueda, contra PostgreSQL (migración 0024).

- Emitir encola ``kapataz.index_invoice`` en la misma transacción, con solo
  identificadores, y un worker real lo procesa.
- Salen citables (id y número), con el presupuesto del que vienen (Borja,
  17/12/2026), y solo en su cuenta (RN-10).
- La rectificativa por sustitución ocupa el sitio de la sustituida, y sus dos
  indexados se esperan.
- ``chunks.invoice_id`` no tiene clave foránea (ADR-017), pero las mismas
  restricciones de la tabla valen para él.
"""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from kapataz.application.ports.search import SearchOrigin, SearchQuery, SearchResult
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.application.use_cases.search.index_invoice import IndexInvoice
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import CorrectionType, RecipientType
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.money import Money
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.queue.sql_queue import INDEX_INVOICE_TASK, INDEXING_QUEUE
from kapataz.infrastructure.queue.worker_app import (
    build_procrastinate_app,
    procrastinate_conninfo,
    run_worker,
)
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import (
    GENERAL,
    DirectIssue,
    add_accepted_quote,
    add_customer,
    add_draft,
    add_draft_from_quote,
    corrective_of,
    create_account,
)
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt

pytestmark = pytest.mark.req("RF-CO-04")

ISSUED_AT = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
# Lo que tarda como mucho en notarse que una transacción espera a otra.
BLOCKED_FOR = 0.5
INSERT_INVOICE_CHUNK = (
    "INSERT INTO chunks (id, tenant_id, invoice_id, quote_version_id, document_kind, "
    "chunk_kind, line_position, customer_id, issue_date, amount, content) "
    "VALUES (:id, :tenant_id, :invoice_id, :quote_version_id, :document_kind, :chunk_kind, "
    ":line_position, :customer_id, :issue_date, :amount, :content)"
)


@pytest.fixture
def account(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    return tenant_id, asyncio.run(add_customer(app_factory, tenant_id))


def _issue(app_factory, tenant_id: TenantId, invoice_id: InvoiceId, minute: int = 0) -> Invoice:
    clock = FrozenClock(ISSUED_AT.replace(minute=minute))
    return asyncio.run(DirectIssue(app_factory, clock).execute(tenant_id, invoice_id)).invoice


def _full(app_factory, account, minute: int = 0) -> Invoice:
    return _issue(app_factory, account[0], asyncio.run(add_draft(app_factory, *account)), minute)


def _substitution(app_factory, account, original: Invoice) -> Invoice:
    tenant_id, customer_id = account
    difference = corrective_of(tenant_id, customer_id, original)
    substitution = replace(
        difference,
        correction_type=CorrectionType.SUBSTITUTION,
        rectified=tuple(
            replace(item, rectified_base=original.totals.base, rectified_tax=original.totals.tax)
            for item in difference.rectified
        ),
    )

    async def add() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.invoices.add_draft(substitution)
            await uow.commit()

    asyncio.run(add())
    return _issue(app_factory, tenant_id, substitution.id, minute=30)


def _index(app_factory, tenant_id: TenantId, invoice_id: InvoiceId):
    return asyncio.run(IndexInvoice(app_factory, FakeEmbeddings()).execute(tenant_id, invoice_id))


def _search(database, tenant_id, text: str, embeddings=None) -> SearchResult:
    async def run() -> SearchResult:
        engine = database.engine(APP_ROLE)
        try:
            search = HybridPostgresSearch(engine, embeddings)
            return await search.search(tenant_id, SearchQuery(text=text))
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _indexed_invoices(database, tenant_id) -> set[object]:
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT DISTINCT invoice_id FROM chunks WHERE tenant_id = :t AND invoice_id IS NOT NULL",
        {"t": tenant_id},
    )
    return {row[0] for row in rows}


# ------------------------------------------------------------ encontrarla


@pytest.mark.req("RF-CO-03")
def test_una_factura_emitida_se_encuentra_con_lo_que_hace_falta_para_citarla(
    database, app_factory, account
):
    tenant_id, customer_id = account
    invoice = _full(app_factory, account)
    assert _index(app_factory, tenant_id, invoice.id).with_vectors is True

    [hit] = _search(database, tenant_id, "mano de obra", FakeEmbeddings()).hits

    assert (hit.origin, hit.document_id) == (SearchOrigin.APP_INVOICE, invoice.id)
    assert (hit.invoice_number, hit.invoice_quote_id) == (str(invoice.number), None)
    assert (hit.quote_number, hit.quote_status) == (None, None)
    assert (hit.customer_id, hit.issue_date) == (customer_id, date(2026, 11, 20))
    # La base de la factura y la de la línea, calculadas por el dominio.
    assert {chunk.amount for chunk in hit.chunks} >= {Money.of("1250.00"), Money.of("1000.00")}


@pytest.mark.req("RF-PR-02")
def test_la_que_viene_de_un_presupuesto_sale_con_el_y_el_presupuesto_tambien(
    database, app_factory, account
):
    tenant_id, customer_id = account
    version = asyncio.run(
        add_accepted_quote(
            app_factory,
            tenant_id,
            customer_id,
            recipient_type=RecipientType.BUSINESS,
            dwelling_over_two_years=None,
            subject="Reforma de baño",
        )
    )
    invoice = _issue(
        app_factory,
        tenant_id,
        asyncio.run(
            add_draft_from_quote(app_factory, tenant_id, customer_id, version, treatment=GENERAL)
        ),
    )
    quote_id = run_sql(
        database, OWNER_ROLE, "SELECT quote_id FROM quote_versions WHERE id = :v", {"v": version.id}
    )[0][0]
    asyncio.run(IndexQuote(app_factory, FakeEmbeddings()).execute(tenant_id, quote_id))
    _index(app_factory, tenant_id, invoice.id)

    hits = _search(database, tenant_id, "reforma de baño").hits

    # La misma obra, dos veces: sin agrupar (Borja, 17/12/2026).
    assert {(hit.origin, hit.document_id) for hit in hits} == {
        (SearchOrigin.APP_QUOTE, quote_id),
        (SearchOrigin.APP_INVOICE, invoice.id),
    }
    [from_quote] = [hit for hit in hits if hit.origin is SearchOrigin.APP_INVOICE]
    assert from_quote.invoice_quote_id == quote_id


def test_un_borrador_y_una_rectificativa_por_diferencias_no_se_encuentran(
    database, app_factory, account
):
    tenant_id, customer_id = account
    draft_id = asyncio.run(add_draft(app_factory, *account))
    assert _index(app_factory, tenant_id, draft_id).status is IndexingStatus.NOT_SENT

    original = _full(app_factory, account)
    difference = corrective_of(tenant_id, customer_id, original)

    async def add() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.invoices.add_draft(difference)
            await uow.commit()

    asyncio.run(add())
    _issue(app_factory, tenant_id, difference.id, minute=10)

    assert _index(app_factory, tenant_id, difference.id).status is IndexingStatus.NOT_INDEXED
    assert _indexed_invoices(database, tenant_id) == set()


@pytest.mark.req("RN-10")
@pytest.mark.owasp("LLM08")
def test_la_factura_de_otra_cuenta_ni_se_encuentra_ni_se_indexa(database, app_factory, account):
    tenant_id, _ = account
    invoice = _full(app_factory, account)
    _index(app_factory, tenant_id, invoice.id)
    other = asyncio.run(create_account(app_factory))

    assert _search(database, other, "mano de obra", FakeEmbeddings()).hits == ()
    assert _index(app_factory, other, invoice.id).status is IndexingStatus.NOT_SENT


# ------------------------------------------------------------ sustitución


@pytest.mark.req("RF-FA-04")
def test_la_sustituta_ocupa_el_sitio_de_la_sustituida(database, app_factory, account):
    tenant_id, _ = account
    original = _full(app_factory, account)
    _index(app_factory, tenant_id, original.id)

    substitution = _substitution(app_factory, account, original)
    assert _index(app_factory, tenant_id, substitution.id).status is IndexingStatus.INDEXED

    assert _indexed_invoices(database, tenant_id) == {substitution.id}
    [hit] = _search(database, tenant_id, "mano de obra").hits
    assert (hit.document_id, hit.invoice_number) == (substitution.id, str(substitution.number))
    # El indexado de la sustituida que llega tarde no la devuelve a la búsqueda.
    assert _index(app_factory, tenant_id, original.id).status is IndexingStatus.SUPERSEDED
    assert _indexed_invoices(database, tenant_id) == {substitution.id}


def test_el_indexado_de_la_sustituta_espera_al_de_la_sustituida(app_factory, account):
    tenant_id, _ = account
    original = _full(app_factory, account)
    substitution = _substitution(app_factory, account, original)

    async def lock_substitution() -> bool | None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.search_index.lock_invoice(substitution.id, replaces=(original.id,))

    async def scenario() -> tuple[bool, bool | None, bool | None]:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            # El indexado de la sustituida, a medias: ya la ve sustituida.
            substituted = await uow.search_index.lock_invoice(original.id)
            locking = asyncio.create_task(lock_substitution())
            await asyncio.sleep(BLOCKED_FOR)
            waited = not locking.done()
            await uow.commit()
        return waited, substituted, await locking

    waited, original_substituted, substitution_substituted = asyncio.run(scenario())

    assert waited, "El indexado de la sustituta no ha esperado al FOR NO KEY UPDATE."
    assert (original_substituted, substitution_substituted) == (True, False)


# ------------------------------------------------------------ emitir encola, el worker indexa


class _AliveProbe:
    async def ping(self) -> bool:
        return True


def _app(database):
    url = database.urls[APP_ROLE].render_as_string(hide_password=False)
    options = f"-c role={APP_ROLE}" if database.set_role else ""
    return build_procrastinate_app(procrastinate_conninfo(url), connection_options=options)


def test_emitir_encola_y_el_worker_indexa(database, app_factory, account, tmp_path: Path):
    tenant_id, _ = account
    invoice = _full(app_factory, account)

    jobs = (
        "SELECT queue_name, task_name, args, status FROM procrastinate.procrastinate_jobs "
        "WHERE args->>'invoice_id' = :i"
    )
    [(queue, task, args, status)] = run_sql(database, OWNER_ROLE, jobs, {"i": str(invoice.id)})
    assert (queue, task, status) == (INDEXING_QUEUE, INDEX_INVOICE_TASK, "todo")
    # Solo identificadores (ADR-015).
    args = args if isinstance(args, dict) else json.loads(args)
    assert args == {"tenant_id": str(tenant_id), "invoice_id": str(invoice.id)}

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
            index_invoice=IndexInvoice(app_factory, FakeEmbeddings()),
        ),
        loop_factory=asyncio.SelectorEventLoop,
    )

    assert run_sql(database, OWNER_ROLE, jobs, {"i": str(invoice.id)}) == []
    [hit] = _search(database, tenant_id, "mano de obra").hits
    assert hit.document_id == invoice.id


# ------------------------------------------------------------ la tabla


def _chunk_row(tenant_id, customer_id, invoice_id, **changes):
    return {
        "id": uuid4(),
        "tenant_id": tenant_id,
        "invoice_id": invoice_id,
        "quote_version_id": None,
        "document_kind": "factura",
        "chunk_kind": "document",
        "line_position": None,
        "customer_id": customer_id,
        "issue_date": date(2026, 11, 20),
        "amount": 125000,
        "content": "Reforma de baño",
        **changes,
    }


@pytest.mark.req("RN-F-08")
def test_un_fragmento_de_factura_es_factura_de_un_solo_origen_y_no_se_repite(
    database, app_factory, account
):
    tenant_id, customer_id = account
    invoice = _full(app_factory, account)
    version = asyncio.run(
        add_accepted_quote(
            app_factory,
            tenant_id,
            customer_id,
            recipient_type=RecipientType.BUSINESS,
            dwelling_over_two_years=None,
        )
    )
    row = _chunk_row(tenant_id, customer_id, invoice.id)
    cases = {
        "ck_chunks_one_document": [{**row, "quote_version_id": version.id}],
        "ck_chunks_document_kind": [{**row, "document_kind": "presupuesto"}],
        "uq_chunks_position": [row, {**row, "id": uuid4()}],
    }

    assert attempt(database, APP_ROLE, [(INSERT_INVOICE_CHUNK, row)], tenant_id=tenant_id) is None
    for constraint, rows in cases.items():
        rejected = attempt(
            database, APP_ROLE, [(INSERT_INVOICE_CHUNK, r) for r in rows], tenant_id=tenant_id
        )
        assert rejected is not None, constraint
        assert constraint in rejected.message, rejected
