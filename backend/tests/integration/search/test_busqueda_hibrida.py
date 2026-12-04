"""HybridPostgresSearch contra PostgreSQL: texto, vectores y RRF por documento (ADR-007).

Los fragmentos se escriben con SQL y vectores fijados a mano (``search_support``)
para colocar cada documento donde lo quiere la prueba; la consulta se
vectoriza con ``FakeEmbeddings`` de vectores fijados, como pide ADR-007. El
indexado de verdad (troceado y vectores calculados) está en ``test_indexado.py``.
"""

import asyncio
import json
import os
from datetime import date
from pathlib import Path

import pytest

from kapataz.application.ports.search import (
    ChunkKind,
    SearchFilters,
    SearchMode,
    SearchQuery,
    SearchResult,
)
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.embeddings.local_embeddings import LocalEmbeddings
from kapataz.infrastructure.embeddings.pinning import load_pinned_models
from kapataz.infrastructure.search.hybrid_postgres_search import PER_DOCUMENT, HybridPostgresSearch
from tests.integration.conftest import APP_ROLE
from tests.pdf_support import REPO_ROOT
from tests.search_support import MODEL_B, add_chunk

DIMENSION = 3
QUERY = "magnetotérmico"
QUERY_VECTOR = (1.0, 0.0, 0.0)
NEAR = [1.0, 0.0, 0.0]
FAR = [0.0, 1.0, 0.0]


def _embeddings(**options) -> FakeEmbeddings:
    return FakeEmbeddings(dimension=DIMENSION, fixed={QUERY: QUERY_VECTOR}, **options)


def _search(database, tenant_id, query: SearchQuery, embeddings) -> SearchResult:
    async def run() -> SearchResult:
        engine = database.engine(APP_ROLE)
        try:
            return await HybridPostgresSearch(engine, embeddings).search(tenant_id, query)
        finally:
            await engine.dispose()

    return asyncio.run(run())


@pytest.fixture
def three_documents(database, approve):
    """A: lo encuentra el texto (nombre exacto) y no tiene vector cercano. B: lo encuentra
    el vector (paráfrasis) y no tiene la palabra. C: ni una cosa ni otra."""
    by_text, a = approve()
    by_vector, b = approve(like=a)
    unrelated, c = approve(DocumentKind.QUOTE, like=a)
    model = _embeddings().model.id
    add_chunk(database, a, "Sustitución de magnetotérmico en el cuadro de la comunidad")
    add_chunk(database, b, "Protección del circuito de la cocina", embeddings={model: NEAR})
    add_chunk(database, c, "Pintura de la fachada", embeddings={model: FAR})
    return by_text, by_vector, unrelated, a


@pytest.mark.req("RF-CO-04")
def test_salen_el_que_solo_encuentra_el_texto_y_el_que_solo_encuentra_el_vector(
    database, three_documents
):
    by_text, by_vector, unrelated, historical = three_documents

    result = _search(database, historical.tenant_id, SearchQuery(text=QUERY), _embeddings())

    assert result.mode is SearchMode.HYBRID
    hits = {hit.source_document_id: hit for hit in result.hits}
    assert (hits[by_text.id].text_rank, hits[by_text.id].vector_rank) == (1, None)
    assert (hits[by_vector.id].text_rank, hits[by_vector.id].vector_rank) == (None, 1)
    # Los dos por delante del que no encuentra ninguna de las dos (vector lejano).
    assert [hit.source_document_id for hit in result.hits][:2] == [by_text.id, by_vector.id]
    assert result.hits[-1].source_document_id == unrelated.id


@pytest.mark.req("RF-CO-04")
def test_el_resultado_trae_el_documento_y_sus_fragmentos(database, approve):
    document, historical = approve()
    add_chunk(database, historical, "Reforma del baño completo")
    add_chunk(database, historical, "Alicatado del baño", line_position=0)

    result = _search(database, historical.tenant_id, SearchQuery(text="baño"), _embeddings())

    [hit] = result.hits
    assert hit.source_document_id == document.id
    assert (hit.document_kind, hit.customer_id, hit.issue_date) == (
        DocumentKind.INVOICE,
        historical.customer_id,
        historical.issue_date,
    )
    by_position = {chunk.line_position: chunk for chunk in hit.chunks}
    assert by_position[None].kind is ChunkKind.DOCUMENT
    assert by_position[None].text == "Reforma del baño completo"
    assert by_position[None].amount == historical.base
    assert by_position[0].kind is ChunkKind.LINE
    assert by_position[0].amount == historical.lines[0].amount
    assert hit.score > 0


@pytest.mark.req("RF-CO-04")
def test_el_texto_va_sin_tildes_y_basta_una_palabra(database, approve):
    document, historical = approve()
    add_chunk(database, historical, "Reforma del baño completo")

    for text in ("BANO", "baño de la comunidad", "reforma integral de cocina"):
        result = _search(database, historical.tenant_id, SearchQuery(text=text), None)
        assert [hit.source_document_id for hit in result.hits] == [document.id], text


@pytest.mark.req("RF-CO-04")
def test_una_consulta_solo_de_palabras_vacias_no_falla(database, approve):
    _, historical = approve()
    add_chunk(database, historical, "Reforma del baño completo")

    result = _search(database, historical.tenant_id, SearchQuery(text="de la el"), None)

    assert result.hits == ()


@pytest.mark.req("RF-CO-04")
def test_un_documento_con_muchas_lineas_no_tapa_a_los_demas(database, approve):
    many, historical = approve()
    for position in range(2):
        add_chunk(database, historical, "Cableado", line_position=position)
    add_chunk(database, historical, "Cableado de la nave")
    other, second = approve(like=historical)
    add_chunk(database, second, "Cableado del garaje")

    result = _search(database, historical.tenant_id, SearchQuery(text="cableado"), None)

    assert {hit.source_document_id for hit in result.hits} == {many.id, other.id}
    assert all(len(hit.chunks) <= PER_DOCUMENT for hit in result.hits)


@pytest.mark.req("RF-CO-04")
def test_los_filtros_van_en_sql(database, approve):
    invoice, a = approve()
    quote, b = approve(DocumentKind.QUOTE, like=a)
    model = _embeddings().model.id
    for historical in (a, b):
        add_chunk(database, historical, "Cuadro eléctrico", embeddings={model: NEAR})
    tenant_id = a.tenant_id

    def found(**filters) -> set[object]:
        query = SearchQuery(text="cuadro", filters=SearchFilters(**filters))
        return {
            hit.source_document_id
            for hit in _search(database, tenant_id, query, _embeddings()).hits
        }

    assert found() == {invoice.id, quote.id}
    assert found(kind=DocumentKind.QUOTE) == {quote.id}
    assert found(customer_id=a.customer_id) == {invoice.id, quote.id}
    day = a.issue_date
    assert found(issued_from=day, issued_to=day) == {invoice.id, quote.id}
    assert found(issued_to=date(day.year - 1, 1, 1)) == set()


@pytest.mark.req("RF-CO-04")
def test_el_limite_de_resultados(database, approve):
    _, first = approve()
    add_chunk(database, first, "Cuadro eléctrico")
    for _ in range(6):
        _, historical = approve(like=first)
        add_chunk(database, historical, "Cuadro eléctrico")

    default = _search(database, first.tenant_id, SearchQuery(text="cuadro"), None)
    two = _search(database, first.tenant_id, SearchQuery(text="cuadro", limit=2), None)

    assert (len(default.hits), len(two.hits)) == (5, 2)


# ------------------------------------------------------------ solo texto (ADR-007, ajuste 1)


@pytest.mark.req("RF-CO-04")
@pytest.mark.req("RNF-08")
def test_si_el_modelo_falla_busca_solo_por_texto_y_no_registra_la_consulta(
    database, three_documents, captured_logs
):
    by_text, _, _, historical = three_documents

    result = _search(
        database, historical.tenant_id, SearchQuery(text=QUERY), _embeddings(available=False)
    )

    assert result.mode is SearchMode.TEXT_ONLY
    assert [hit.source_document_id for hit in result.hits] == [by_text.id]
    events = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    [event] = [event for event in events if event["event"] == "busqueda_solo_texto"]
    assert event["motivo"] == "EmbeddingModelUnavailableError"
    assert event["tenant_id"] == str(historical.tenant_id)
    assert QUERY not in captured_logs.getvalue()


class _WrongDimension(FakeEmbeddings):
    """Un modelo que anuncia una dimensión y devuelve otra (ADR-007, LLM08)."""

    async def embed_query(self, text: str):
        return (*await super().embed_query(text), 0.5)


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("LLM08")
def test_un_vector_de_otra_dimension_busca_solo_por_texto(database, three_documents, captured_logs):
    by_text, _, _, historical = three_documents
    embeddings = _WrongDimension(dimension=DIMENSION, fixed={QUERY: QUERY_VECTOR})

    result = _search(database, historical.tenant_id, SearchQuery(text=QUERY), embeddings)

    assert result.mode is SearchMode.TEXT_ONLY
    assert [hit.source_document_id for hit in result.hits] == [by_text.id]
    events = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    [event] = [event for event in events if event["event"] == "busqueda_solo_texto"]
    assert event["motivo"] == "dimension_distinta"
    assert QUERY not in captured_logs.getvalue()


@pytest.mark.req("RF-CO-04")
def test_sin_modelo_configurado_solo_texto(database, three_documents):
    by_text, _, _, historical = three_documents

    result = _search(database, historical.tenant_id, SearchQuery(text=QUERY), None)

    assert result.mode is SearchMode.TEXT_ONLY
    assert [hit.source_document_id for hit in result.hits] == [by_text.id]


# ------------------------------------------------------------ un solo modelo (LLM08)


@pytest.mark.owasp("LLM08")
@pytest.mark.req("RF-CO-04")
def test_no_mezcla_vectores_de_otro_modelo_ni_de_otra_dimension(database, approve):
    same_model, a = approve()
    other_model, b = approve(like=a)
    other_dimension, c = approve(like=a)
    model = _embeddings().model.id
    add_chunk(database, a, "Pintura de la fachada", embeddings={model: FAR})
    # El vector más cercano posible, pero de otro modelo: no se compara.
    add_chunk(database, b, "Pintura del portal", embeddings={MODEL_B: NEAR})
    # Del mismo modelo, pero con otra dimensión (un índice mal hecho): tampoco, y no rompe.
    add_chunk(database, c, "Pintura del garaje", embeddings={model: [1.0, 0.0, 0.0, 0.0]})

    result = _search(database, a.tenant_id, SearchQuery(text=QUERY), _embeddings())

    assert [hit.source_document_id for hit in result.hits] == [same_model.id]
    assert result.hits[0].vector_rank == 1
    assert other_model.id not in {hit.source_document_id for hit in result.hits}
    assert other_dimension.id not in {hit.source_document_id for hit in result.hits}


# ------------------------------------------------------------ con un modelo real, si está en local

MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODELS_DIR = Path(os.environ.get("KAPATAZ_EMBEDDINGS_DIR") or REPO_ROOT / "models" / "embeddings")


def _minilm_present() -> bool:
    model = load_pinned_models()[MINILM]
    return all((MODELS_DIR / model.directory / file.path).is_file() for file in model.files)


@pytest.mark.slow
@pytest.mark.req("RF-CO-04")
@pytest.mark.skipif(
    not _minilm_present(),
    reason=f"{MINILM} no está en local ({MODELS_DIR}); CI no lo tiene ni lo descarga.",
)
def test_indexa_y_encuentra_una_parafrasis_con_minilm(database, app_factory, approve):
    document, historical = approve()
    embeddings = LocalEmbeddings.from_pinned(MINILM, MODELS_DIR)
    asyncio.run(
        IndexHistoricalDocument(app_factory, embeddings).execute(historical.tenant_id, document.id)
    )

    # Ninguna palabra en común con «Cuadro eléctrico» ni «Cableado»: solo el vector.
    result = _search(
        database, historical.tenant_id, SearchQuery(text="instalación de luz"), embeddings
    )

    assert result.mode is SearchMode.HYBRID
    [hit] = result.hits
    assert (hit.source_document_id, hit.text_rank, hit.vector_rank) == (document.id, None, 1)
