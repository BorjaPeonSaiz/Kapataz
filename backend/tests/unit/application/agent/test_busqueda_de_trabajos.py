"""``buscar_trabajos_similares``: restitución, límites, contenido sospechoso y «no hay datos».

S5-04 (límites), S5-07 (marca de contenido sospechoso) y hueco 22 de
``docs/04`` (cuándo responde que no hay nada parecido).
"""

import asyncio
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from uuid import UUID

import pytest

from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.references import EntityRef, RefKind
from kapataz.application.agent.results import ToolExecutionError, UntrustedText
from kapataz.application.agent.similar_work import (
    NO_RESULTS,
    SimilarWorkExecutor,
    SimilarWorkLimits,
    is_relevant,
)
from kapataz.application.agent.tool_specs import SimilarWorkArgs
from kapataz.application.ports.agent import AgentStepRecord
from kapataz.application.ports.search import (
    ChunkKind,
    MatchedChunk,
    SearchHit,
    SearchMode,
    SearchOrigin,
    SearchQuery,
    SearchResult,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.ids import InvoiceId, QuoteId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.infrastructure.llm.fake_llm import FakeReply, FakeToolCall
from tests.agent_support import NOW, TENANT, USER, agent, run_turn
from tests.fakes.agent_store import InMemoryAgentStore
from tests.fakes.recording import RecordingLlm
from tests.interpretation_support import CUSTOMER_ADDRESS, CUSTOMER_NAME

pytestmark = pytest.mark.req("RF-CO-04")

CUSTOMER = CustomerId(UUID(int=7))


def _hit(
    number: int,
    *,
    text_rank: int | None = 1,
    vector_rank: int | None = 1,
    similarity: float | None = 0.8,
    suspicious: bool = False,
    chunks: int = 1,
) -> SearchHit:
    return SearchHit(
        document_id=SourceDocumentId(UUID(int=100 + number)),
        origin=SearchOrigin.HISTORICAL,
        document_kind=DocumentKind.INVOICE,
        customer_id=CUSTOMER,
        issue_date=date(2025, 5, number),
        score=0.03,
        text_rank=text_rank,
        vector_rank=vector_rank,
        chunks=tuple(
            MatchedChunk(
                line_position=None if index == 0 else index,
                kind=ChunkKind.DOCUMENT if index == 0 else ChunkKind.LINE,
                text=f"Reforma de baño, fragmento {index}",
                amount=Money.of("1200.00"),
                text_rank=1,
                vector_rank=1,
            )
            for index in range(chunks)
        ),
        vector_similarity=similarity,
        suspicious=suspicious,
    )


@dataclass
class StubSearch:
    hits: tuple[SearchHit, ...] = ()
    queries: list[tuple[TenantId, SearchQuery]] = field(default_factory=list)

    async def search(self, tenant_id: TenantId, query: SearchQuery) -> SearchResult:
        self.queries.append((tenant_id, query))
        return SearchResult(self.hits, SearchMode.HYBRID)


def _context(calls: int = 1) -> ToolContext:
    return ToolContext(
        tenant_id=TENANT,
        user_id=UserId(UUID(int=2)),
        conversation_id=ConversationId(UUID(int=4)),
        agent_run_id=AgentRunId(UUID(int=3)),
        now=NOW,
        today=date(2026, 12, 3),
        calls={ToolName.SEARCH_SIMILAR_WORK: calls},
    )


def _execute(executor: SimilarWorkExecutor, context: ToolContext | None = None):
    return asyncio.run(
        executor.execute(context or _context(), SimilarWorkArgs(descripcion="reforma de baño"))
    )


def test_devuelve_hasta_cinco_documentos_con_sus_fragmentos_como_dato():
    search = StubSearch(tuple(_hit(n, chunks=5) for n in range(1, 6)))

    output = _execute(SimilarWorkExecutor(search, InMemoryAgentStore()))

    [(tenant, query)] = search.queries
    assert tenant == TENANT
    assert query.limit == 5
    documents = output.data["documentos"]
    assert len(documents) == 5
    first = documents[0]
    assert first["documento"] == EntityRef(RefKind.DOCUMENT, UUID(int=101))
    assert first["cliente"] == EntityRef(RefKind.CUSTOMER, CUSTOMER)
    assert first["coincide_por"] == "texto_y_significado"
    # Como mucho 3 fragmentos, enteros y marcados como texto de terceros.
    assert len(first["fragmentos"]) == 3
    assert first["fragmentos"][0]["texto"] == UntrustedText("Reforma de baño, fragmento 0")
    assert first["fragmentos"][0]["base_imponible"] == Money.of("1200.00")
    assert output.row_count == 5
    assert not output.suspicious


@pytest.mark.req("RF-PR-02")
@pytest.mark.req("RF-CO-03")
def test_una_factura_de_la_app_sale_con_su_referencia_y_la_de_su_presupuesto():
    invoice_id = InvoiceId(UUID(int=800))
    quote_id = QuoteId(UUID(int=900))
    hit = replace(
        _hit(1),
        document_id=invoice_id,
        origin=SearchOrigin.APP_INVOICE,
        invoice_number="F-2026-0012",
        invoice_quote_id=quote_id,
    )
    loose = replace(hit, document_id=InvoiceId(UUID(int=801)), invoice_quote_id=None)

    output = _execute(SimilarWorkExecutor(StubSearch((hit, loose)), InMemoryAgentStore()))

    from_quote, alone = output.data["documentos"]
    # La misma referencia que da listar_facturas.
    assert from_quote["documento"] == EntityRef(RefKind.INVOICE, invoice_id)
    assert from_quote["documento"].info.number == "F-2026-0012"
    assert from_quote["tipo"] == "factura"
    # La obra también puede salir como presupuesto (Borja, 17/12/2026): así se ve
    # que es la misma, y el presupuesto vale como presupuesto_parecido.
    assert from_quote["presupuesto"] == EntityRef(RefKind.QUOTE, quote_id)
    assert "presupuesto" not in alone


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM01")
@pytest.mark.req("RF-PR-02")
@pytest.mark.req("RF-CO-03")
def test_un_presupuesto_de_la_app_sale_con_su_referencia_su_numero_y_su_estado():
    quote_id = QuoteId(UUID(int=900))
    hit = replace(
        _hit(1),
        document_id=quote_id,
        origin=SearchOrigin.APP_QUOTE,
        document_kind=DocumentKind.QUOTE,
        quote_number="P-2025-0007",
        quote_status=QuoteStatus.ACCEPTED,
    )

    output = _execute(SimilarWorkExecutor(StubSearch((hit, _hit(2))), InMemoryAgentStore()))

    from_app, imported = output.data["documentos"]
    # La misma referencia que da listar_presupuestos: vale como presupuesto_parecido.
    assert from_app["documento"] == EntityRef(RefKind.QUOTE, quote_id)
    assert from_app["tipo"] == "presupuesto"
    info = from_app["documento"].info
    assert (info.number, info.quote_status) == ("P-2025-0007", "accepted")
    assert imported["documento"] == EntityRef(RefKind.DOCUMENT, UUID(int=102))
    assert (imported["documento"].info.number, imported["documento"].info.quote_status) == (
        None,
        None,
    )


def test_un_documento_con_contenido_sospechoso_marca_el_resultado():
    search = StubSearch((_hit(1), _hit(2, suspicious=True)))

    output = _execute(SimilarWorkExecutor(search, InMemoryAgentStore()))

    assert output.suspicious
    assert [d["contenido_sospechoso"] for d in output.data["documentos"]] == [False, True]


@pytest.mark.req("RF-CO-06")
def test_solo_por_vectores_y_poco_parecido_no_cuenta_y_sin_nada_lo_dice():
    weak = _hit(1, text_rank=None, similarity=0.41)
    strong = _hit(2, text_rank=None, similarity=0.72)
    by_text = _hit(3, vector_rank=None, similarity=None)
    limits = SimilarWorkLimits(min_vector_similarity=0.6)

    output = _execute(
        SimilarWorkExecutor(StubSearch((weak, strong, by_text)), InMemoryAgentStore(), limits)
    )
    nothing = _execute(SimilarWorkExecutor(StubSearch((weak,)), InMemoryAgentStore(), limits))

    assert [d["coincide_por"] for d in output.data["documentos"]] == ["significado", "texto"]
    assert nothing.data == {"resultado": NO_RESULTS, "documentos": []}
    assert nothing.row_count == 0


def test_la_regla_de_relevancia():
    assert is_relevant(_hit(1, text_rank=None, similarity=0.1), None)
    assert is_relevant(_hit(1, text_rank=3, similarity=0.1), 0.6)
    assert is_relevant(_hit(1, text_rank=None, similarity=0.6), 0.6)
    assert not is_relevant(_hit(1, text_rank=None, similarity=0.59), 0.6)
    assert not is_relevant(_hit(1, text_rank=None, similarity=None), 0.6)


@pytest.mark.owasp("LLM10")
def test_como_mucho_tres_busquedas_por_turno():
    search = StubSearch((_hit(1),))
    executor = SimilarWorkExecutor(search, InMemoryAgentStore())

    _execute(executor, _context(calls=3))
    with pytest.raises(ToolExecutionError):
        _execute(executor, _context(calls=4))

    assert len(search.queries) == 1


@pytest.mark.owasp("LLM10")
def test_como_mucho_sesenta_busquedas_por_hora_y_cuenta():
    store = InMemoryAgentStore()
    for position in range(60):
        store.steps.append(_step(position, NOW - timedelta(minutes=59)))
    store.steps.append(_step(99, NOW - timedelta(minutes=61)))  # fuera de la hora
    search = StubSearch((_hit(1),))

    with pytest.raises(ToolExecutionError):
        _execute(SimilarWorkExecutor(search, store))
    store.steps.pop(0)
    _execute(SimilarWorkExecutor(search, store))

    assert len(search.queries) == 1


def _step(position: int, at) -> AgentStepRecord:
    return AgentStepRecord(
        tenant_id=TENANT,
        agent_run_id=AgentRunId(UUID(int=500)),
        position=position,
        iteration=1,
        tool=ToolName.SEARCH_SIMILAR_WORK,
        allowed=True,
        valid=True,
        suspicious=False,
        parameters={},
        row_count=1,
        duration_ms=5,
        started_at=at,
    )


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM02")
def test_la_descripcion_llega_a_la_busqueda_con_los_datos_reales():
    search = StubSearch((_hit(1),))
    llm = RecordingLlm(
        script=[
            FakeReply(
                tool_calls=(
                    FakeToolCall(
                        "buscar_trabajos_similares",
                        {"descripcion": "reforma de baño de [CLIENTE_1] en [DIRECCION_1]"},
                    ),
                )
            ),
            FakeReply(text="Encontrado."),
        ]
    )
    store = InMemoryAgentStore()
    setup = agent(
        llm,
        executors={ToolName.SEARCH_SIMILAR_WORK: SimilarWorkExecutor(search, store)},
        store=store,
    )

    run_turn(setup.orchestrator, f"¿Hice algo así para {CUSTOMER_NAME} en {CUSTOMER_ADDRESS}?")

    [(tenant, query)] = search.queries
    assert tenant == USER.tenant_id
    assert query.text == f"reforma de baño de {CUSTOMER_NAME} en {CUSTOMER_ADDRESS}"
    result = llm.received[1].steps[0].results[0].content.text
    assert CUSTOMER_NAME not in result
