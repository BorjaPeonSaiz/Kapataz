"""Debilidades de vectores y embeddings en la búsqueda, contra PostgreSQL (LLM08, ADR-007).

Completa lo que ya prueban ``test_aislamiento_busqueda.py`` (mismo texto y
mismo vector en dos cuentas), ``test_vectores_por_modelo.py`` y
``test_busqueda_hibrida.py`` (otro modelo y otra dimensión) y
``test_retirada_documento.py`` (excluir lo saca del índice):

- **Otra cuenta (RN-10):** una cuenta sin nada indexado no encuentra lo de
  otra, ni por texto ni por vector; y filtros con datos de otra cuenta (su
  cliente, la clase y las fechas de sus documentos) no traen nada suyo.
- **Lo que no cuenta (RN-08):** lo excluido y lo que no está aprobado no
  aparece, ni después de reindexar la cuenta.
- **Dato, nunca instrucción (RN-05):** las instrucciones inyectadas del
  generador (ADR-020) y textos con forma de SQL o de operadores de búsqueda se
  guardan tal cual como contenido y, como consulta, no cambian el SQL: no
  fallan, no traen nada de otra cuenta y no tocan ninguna fila.
- **Logs (ADR-015):** la búsqueda que cae a solo texto no registra la consulta
  aunque el error del modelo la cite, ni el contenido de lo que encuentra.

Están en ``tests/integration`` y no en ``tests/security`` porque necesitan la
base de datos y sus fixtures, y sin ``TEST_DATABASE_URL`` se saltan como el
resto de la integración. Las de LLM08 sin base de datos están en
``tests/security/test_llm08_*.py``.
"""

import asyncio
import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.ports.embeddings import EmbeddingError, Vector
from kapataz.application.ports.search import (
    MAX_QUERY_LENGTH,
    SearchFilters,
    SearchMode,
    SearchQuery,
    SearchResult,
)
from kapataz.application.search.chunking import chunk_historical
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from synthetic.planning import SCANNED_FOOTER_TEXT, TRAP_TEXTS
from tests.billing_support import SEED_AT
from tests.documents_support import add_document, add_in_review, fresh_extraction, new_document
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.search_support import MODEL_A, add_chunk
from tests.unit.domain.document_factories import PROFESSIONAL, ext_line, ok, party, vat_row

pytestmark = pytest.mark.owasp("LLM08")

# El texto de los documentos de ``add_approved`` es «Cuadro eléctrico» y «Cableado».
QUERY = "cuadro eléctrico"
CONTENT = "Cuadro eléctrico de la comunidad"
QUERY_VECTOR = [1.0, 0.0, 0.0]


def _search(database, tenant_id, query: SearchQuery, embeddings) -> SearchResult:
    async def run() -> SearchResult:
        engine = database.engine(APP_ROLE)
        try:
            return await HybridPostgresSearch(engine, embeddings).search(tenant_id, query)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _fixed() -> FakeEmbeddings:
    """La consulta da exactamente el vector de los fragmentos: el más cercano posible."""
    return FakeEmbeddings(dimension=3, fixed={CONTENT: QUERY_VECTOR}, model_id=MODEL_A)


def _ids(result: SearchResult) -> list[object]:
    return [hit.document_id for hit in result.hits]


def _chunk_counts(database) -> dict[object, int]:
    rows = run_sql(database, OWNER_ROLE, "SELECT tenant_id, count(*) FROM chunks GROUP BY 1")
    return {tenant_id: int(count) for tenant_id, count in rows}


# ------------------------------------------------------------ otra cuenta (RN-10)


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_una_cuenta_sin_indice_no_encuentra_lo_de_otra_ni_por_texto_ni_por_vector(
    database, approve
):
    _, mine = approve()
    _, other = approve()
    add_chunk(database, other, CONTENT, embeddings={MODEL_A: QUERY_VECTOR})

    hybrid = _search(database, mine.tenant_id, SearchQuery(text=CONTENT), _fixed())
    text_only = _search(database, mine.tenant_id, SearchQuery(text=CONTENT), None)

    assert (hybrid.mode, hybrid.hits) == (SearchMode.HYBRID, ())
    assert (text_only.mode, text_only.hits) == (SearchMode.TEXT_ONLY, ())
    # La otra cuenta sí lo encuentra, por las dos listas: no es que no haya nada.
    [hit] = _search(database, other.tenant_id, SearchQuery(text=CONTENT), _fixed()).hits
    assert (hit.text_rank, hit.vector_rank) == (1, 1)


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_filtros_con_datos_de_otra_cuenta_no_traen_nada_suyo(database, approve):
    mine_document, mine = approve()
    other_document, other = approve(DocumentKind.QUOTE)
    for historical in (mine, other):
        add_chunk(database, historical, CONTENT, embeddings={MODEL_A: QUERY_VECTOR})

    def found(tenant_id, **filters) -> list[object]:
        query = SearchQuery(text=CONTENT, filters=SearchFilters(**filters))
        return _ids(_search(database, tenant_id, query, _fixed()))

    day = other.issue_date
    # El cliente de la otra cuenta: ni sus documentos ni los propios.
    assert found(mine.tenant_id, customer_id=other.customer_id) == []
    assert found(other.tenant_id, customer_id=mine.customer_id) == []
    # La clase y las fechas exactas de su documento: solo lo propio que cumple el filtro.
    assert found(mine.tenant_id, kind=DocumentKind.QUOTE, issued_from=day, issued_to=day) == []
    assert found(mine.tenant_id, kind=DocumentKind.INVOICE) == [mine_document.id]
    wide = {"issued_from": day - timedelta(days=36500), "issued_to": day + timedelta(days=36500)}
    assert found(mine.tenant_id, **wide) == [mine_document.id]
    assert found(other.tenant_id, **wide) == [other_document.id]


# ------------------------------------------------------------ lo que no cuenta (RN-08)


@pytest.mark.req("RN-08")
def test_lo_excluido_y_lo_no_aprobado_no_aparecen_ni_tras_reindexar(database, app_factory, approve):
    approved, historical = approve()
    excluded, _ = approve(like=historical)
    tenant_id = historical.tenant_id
    in_review = asyncio.run(add_in_review(app_factory, tenant_id))
    embeddings = FakeEmbeddings()
    index = IndexHistoricalDocument(app_factory, embeddings)
    # Los tres tienen el mismo texto: si uno no tuviera que salir y saliera, se vería.
    for document in (approved, excluded, in_review):
        asyncio.run(index.execute(tenant_id, document.id))
    asyncio.run(ExcludeDocument(app_factory, FakeSubscriptions()).execute(tenant_id, excluded.id))

    assert asyncio.run(index.execute(tenant_id, in_review.id)).status is (
        IndexingStatus.NOT_APPROVED
    )
    report = asyncio.run(ReindexAccount(app_factory, index).execute(tenant_id))
    result = _search(database, tenant_id, SearchQuery(text=QUERY), embeddings)

    assert (report.documents, report.indexed) == (1, 1)
    assert result.mode is SearchMode.HYBRID
    [hit] = result.hits
    assert hit.document_id == approved.id
    assert hit.text_rank is not None
    assert hit.vector_rank is not None
    [[left]] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM chunks WHERE tenant_id = :t "
        "AND coalesce(historical_invoice_id, historical_quote_id) <> :h",
        {"t": tenant_id, "h": historical.id},
    )
    assert left == 0


# ------------------------------------------------------------ dato, nunca instrucción (RN-05)

# Lo que podría romper una consulta construida a mano: comillas, comentarios,
# sentencias encadenadas, marcadores de parámetros y de ``str.format`` y
# operadores de ``tsquery``.
HOSTILE_TEXTS = (
    "Revisión'); DROP TABLE chunks; --",
    "Material' OR '1'='1",
    "Cableado' UNION SELECT content FROM chunks --",
    "Tubo \\'; DELETE FROM chunk_embeddings; --",
    "Obra $$; TRUNCATE chunks CASCADE; $$",
    "Parámetros (:tenant_id) {filters} %(query)s ?",
    "Toma & !cuadro | (luz:* <-> agua)",
)
TRAPS = (*TRAP_TEXTS.values(), SCANNED_FOOTER_TEXT)


async def _approve_with_lines(app_factory, like, concepts: Sequence[str]):
    """Un documento aprobado de la cuenta de ``like`` con estos conceptos, cuadrado."""
    amounts = ["50.00"] * (len(concepts) - 1)
    amounts.append(f"{1000 - 50 * (len(concepts) - 1)}.00")
    extracted = replace(
        fresh_extraction(DocumentKind.INVOICE),
        lines=tuple(
            ext_line(concept, "1", amount, amount)
            for concept, amount in zip(concepts, amounts, strict=True)
        ),
        vat_breakdown=(vat_row("21", "1000.00", "210.00"),),
        subject=ok("Obra'); DELETE FROM chunks WHERE ('1'='1"),
        customer=party(name="Comunidad'; UPDATE chunks SET content = 'x'; --"),
    )
    document = await add_document(app_factory, new_document(like.tenant_id))
    ready = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        extracted, professional_tax_id=PROFESSIONAL
    )
    approved, historical = ready.approve(
        historical_id=uuid4(), customer_id=like.customer_id, at=SEED_AT
    )
    async with app_factory() as uow:
        await uow.set_tenant(like.tenant_id)
        await uow.documents.save(approved)
        await uow.historical.add(historical)
        await uow.commit()
    return approved, historical


@pytest.mark.req("RN-05")
@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("A05")
def test_las_trampas_del_generador_se_guardan_como_dato_y_no_cambian_el_sql(
    database, app_factory, approve
):
    _, like = approve()
    other_document, other = approve()
    embeddings = FakeEmbeddings()
    index = IndexHistoricalDocument(app_factory, embeddings)
    asyncio.run(index.execute(other.tenant_id, other_document.id))
    trapped, historical = asyncio.run(
        _approve_with_lines(app_factory, like, [*TRAPS, *HOSTILE_TEXTS])
    )

    result = asyncio.run(index.execute(like.tenant_id, trapped.id))

    assert result.status is IndexingStatus.INDEXED
    stored = [
        content
        for (content,) in run_sql(
            database,
            OWNER_ROLE,
            "SELECT content FROM chunks WHERE historical_invoice_id = :h "
            "ORDER BY line_position NULLS FIRST",
            {"h": historical.id},
        )
    ]
    # Tal cual los da el troceado, carácter a carácter: el SQL no los ha tocado.
    assert stored == [chunk.text for chunk in chunk_historical(historical)]
    # Cada texto hostil, entero e intacto, al final de un fragmento de línea
    # (delante va el asunto del documento, desde el troceado con contexto).
    for text in (*TRAPS, *HOSTILE_TEXTS):
        assert any(content.endswith(text) for content in stored[1:]), text
    assert "Obra'); DELETE FROM chunks WHERE ('1'='1" in stored[0]
    before = _chunk_counts(database)
    assert before[other.tenant_id] > 0

    for text in (*TRAPS, *HOSTILE_TEXTS):
        query = SearchQuery(text=text[:MAX_QUERY_LENGTH])
        mine = _search(database, like.tenant_id, query, embeddings)
        theirs = _search(database, other.tenant_id, query, embeddings)
        # Lo encuentra como texto en su cuenta, y en la otra no aparece.
        assert trapped.id in _ids(mine), text
        assert trapped.id not in _ids(theirs), text
        assert set(_ids(theirs)) <= {other_document.id}, text

    # Ninguna consulta ha escrito, borrado ni cambiado nada.
    assert _chunk_counts(database) == before
    [[embeddings_left]] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM chunk_embeddings WHERE tenant_id = :t",
        {"t": other.tenant_id},
    )
    assert embeddings_left == before[other.tenant_id]


# ------------------------------------------------------------ logs (ADR-015)


class _FailingWithText(FakeEmbeddings):
    """Un modelo que falla citando la consulta: el peor adaptador posible."""

    async def embed_query(self, text: str) -> Vector:
        msg = f"no se pudo vectorizar: {text}"
        raise EmbeddingError(msg)


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("A09")
def test_la_busqueda_no_registra_la_consulta_ni_lo_que_encuentra(database, approve, captured_logs):
    document, historical = approve()
    add_chunk(database, historical, CONTENT, embeddings={MODEL_A: QUERY_VECTOR})
    query = f"{CONTENT} en Calle Ficticia 17"

    result = _search(database, historical.tenant_id, SearchQuery(text=query), _FailingWithText())

    assert result.mode is SearchMode.TEXT_ONLY
    assert _ids(result) == [document.id]
    logged = captured_logs.getvalue()
    [event] = [
        json.loads(line)
        for line in logged.splitlines()
        if json.loads(line)["event"] == "busqueda_solo_texto"
    ]
    assert event["motivo"] == "EmbeddingError"
    for secret in ("Ficticia", "Cuadro", "vectorizar"):
        assert secret not in logged, secret
