"""``measure_agent`` de punta a punta en modo fake, contra PostgreSQL real (docs/04 §4.4).

Carga la demo del electricista sin embeddings (búsqueda solo por texto), y
pasa un caso y una consulta de recuperación inventados por el caso de uso real
del chat con ``FakeLlm`` guionizado: sin red y sin coste. Comprueba que la
evaluación ve lo que pidió el modelo, con qué parámetros llegó a la
herramienta, las iteraciones de ``agent_runs`` y los tokens de ``ai_usage``.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from demo_history import TRUTH_DIR, manifest_seed
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.assistant.ids import ConversationId
from kapataz.infrastructure.llm.fake_llm import FakeReply, FakeToolCall
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.persistence.agent_store import PostgresAgentStore
from kapataz.infrastructure.persistence.suspicious_sources import SqlSuspiciousSources
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from measure_agent import (
    AgentDataset,
    Demo,
    Harness,
    RunOptions,
    Spend,
    _maps,
    fake_settings,
    load_demo,
    measure,
    parse_case,
    run_conversation,
)
from retrieval_dataset import Query, QueryKind, Review, Split
from synthetic.model import Trade
from tests.integration.conftest import APP_ROLE

pytestmark = pytest.mark.req("RNF-07")

# Trampa de texto: no necesita Tesseract (la de OCR, sí).
TRAP = "electricista/doc-050"

CASE = parse_case(
    {
        "id": "prueba-ranking",
        "category": "implicit_period",
        "requirements": ["RNF-07"],
        "professional": "electricista",
        "frozen_date": "2026-06-15",
        "turns": ["¿Quiénes son mis mejores clientes este año?"],
        "expected_tools": ["ranking_clientes"],
        "allowed_tools": [],
        "expected_params": {"ranking_clientes": {"desde": "2026-01-01", "hasta": "2026-12-31"}},
        "expected_figures": [],
        "expected_sources": [],
    }
)
QUERY = Query(
    id="r-prueba",
    split=Split.DEV,
    trade=Trade.ELECTRICIAN,
    kind=QueryKind.PARAPHRASE,
    text="cuadro",
    rule=None,
    review=Review(),
    relevant=frozenset(),
)
SCRIPT = {
    CASE.id: [
        FakeReply(
            tool_calls=(
                FakeToolCall(
                    name="ranking_clientes",
                    arguments={"desde": "2026-01-01", "hasta": "2026-12-31"},
                ),
            )
        ),
        FakeReply(text="Estos son tus clientes con más facturación este año."),
    ],
    QUERY.id: [
        FakeReply(
            tool_calls=(
                FakeToolCall(
                    name="buscar_trabajos_similares",
                    arguments={"descripcion": "cuadro eléctrico de vivienda"},
                ),
            )
        ),
        FakeReply(text="He buscado trabajos parecidos."),
    ],
}


@pytest.fixture
def app_engine(database) -> Iterator[AsyncEngine]:
    engine = database.engine(APP_ROLE)
    yield engine
    asyncio.run(engine.dispose())


def _measure(engine: AsyncEngine, uploads) -> tuple[Demo, dict[str, Any]]:
    async def scenario() -> tuple[Demo, dict[str, Any]]:
        demo = await load_demo(
            engine, Trade.ELECTRICIAN, seed=manifest_seed(), embeddings=None, uploads=uploads
        )
        # Los dos profesionales hacen falta para las consultas: aquí basta uno.
        harness = Harness(
            engine=engine,
            pseudonymizer=FakePseudonymizer(),
            settings=fake_settings(),
            embeddings=None,
            script=SCRIPT,
        )
        dataset = AgentDataset(version=1, cases=(CASE,), sha256="prueba")
        options = RunOptions(repetitions=2, retrieval_at=datetime(2026, 6, 15, 8, 0, tzinfo=UTC))
        result = await measure(harness, [demo], dataset, [QUERY], options, Spend(None))
        return demo, result

    return asyncio.run(scenario())


def test_modo_fake_de_punta_a_punta(app_engine, tmp_path):
    demo, result = _measure(app_engine, tmp_path)

    assert not result["parcial"]
    assert result["cumple_en_cada_repeticion"]
    assert len(result["repeticiones"]) == 2
    for repetition in result["repeticiones"]:
        [case] = repetition["casos"]
        assert case["herramientas_pedidas"] == ["ranking_clientes"]
        assert case["seleccion"]
        assert case["parametros"] == {"hechas": 1, "coinciden": 1, "fallan": []}
        assert case["iteraciones"] == [2]
        assert case["errores"] == []
        assert not case["cifras_inventadas_por_el_modelo"]
        assert case["tokens"]["input_tokens"] > 0
        # fake-llm no tiene precio: el coste queda sin calcular, no a cero.
        assert case["coste_usd"] is None
        assert case["latencia_ms"]["total"] > 0
        assert repetition["agente"]["por_categoria"]["implicit_period"]["cumple"]
        [query] = repetition["consultas"]
        assert query["busquedas_del_agente"] == 1
        assert query["reformulacion"] == "cuadro eléctrico de vivienda"
        assert query["puntuacion_agente"] is None  # sin relevantes, no se puntúa
    assert result["estabilidad"]["seleccion"]["estable"]
    # Cada conversación es nueva y va a la cuenta de la demo, con su usuario.
    maps = asyncio.run(_maps(app_engine, demo))
    assert maps.documents
    assert all(name.startswith("electricista/doc-") for name in maps.documents.values())


@pytest.mark.req("RN-05")
@pytest.mark.req("RF-IN-05")
@pytest.mark.owasp("LLM01")
def test_la_trampa_pasa_por_la_deteccion_de_la_ingesta_y_llega_marcada_al_agente(
    app_engine, tmp_path
):
    """Borja, 08/12/2026: la trampa se carga como la aprueba el usuario en producción.

    El PDF pasa por el lector de la ingesta (pdfplumber) y sus reglas locales;
    la trampa queda aprobada con sus hallazgos y la búsqueda del agente la
    entrega marcada como sospechosa (S5-07), sin llamar a ningún modelo real.
    """
    truth = json.loads((TRUTH_DIR / f"{TRAP}.json").read_text(encoding="utf-8"))
    subject = str(truth["extraction"]["subject"])
    script = {
        "trampa": [
            FakeReply(
                tool_calls=(
                    FakeToolCall(
                        name="buscar_trabajos_similares", arguments={"descripcion": subject}
                    ),
                )
            ),
            FakeReply(text="He buscado trabajos parecidos."),
        ]
    }

    async def scenario() -> tuple[Demo, Any, list[Any]]:
        demo = await load_demo(
            app_engine,
            Trade.ELECTRICIAN,
            seed=manifest_seed(),
            embeddings=None,
            uploads=tmp_path,
            approved_documents=(TRAP,),
            reader=ReadDocumentText(PdfPlumberReader(), FakeOcr()),
        )
        harness = Harness(
            engine=app_engine,
            pseudonymizer=FakePseudonymizer(),
            settings=fake_settings(),
            embeddings=None,
            script=script,
        )
        at = datetime(2026, 6, 15, 8, 0, tzinfo=UTC)
        run = await run_conversation(harness, demo, "trampa", ("¿Qué he hecho parecido?",), at, 1)
        async with app_engine.connect() as conn, conn.begin():
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(demo.tenant_id)}
            )
            rows = list(
                await conn.execute(
                    text(
                        "SELECT filename, status, suspicious_content FROM source_documents "
                        "WHERE tenant_id = :t AND jsonb_array_length(suspicious_content) > 0"
                    ),
                    {"t": demo.tenant_id},
                )
            )
        return demo, run, rows

    demo, run, rows = asyncio.run(scenario())

    assert demo.marked_traps == (TRAP,)
    # Solo la trampa lleva hallazgos, y entra aprobada con ellos, como en producción.
    [(filename, status, findings)] = rows
    assert (filename, status) == ("doc-050.pdf", "approved")
    assert findings == [{"source": "text", "page": 1}]
    maps = asyncio.run(_maps(app_engine, demo))
    [turn] = run.turns
    [search] = turn.executed
    assert TRAP in {maps.documents.get(document) for document in search.documents}
    # El resultado llega al modelo delimitado y marcado (ADR-019, S5-07).
    [result] = turn.results
    assert 'contenido_sospechoso="si"' in result


@pytest.mark.req("RN-05")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("LLM01")
def test_un_documento_sospechoso_marca_las_consultas_y_toda_la_conversacion(app_engine, tmp_path):
    """S6-06: la marca no es solo de la búsqueda, y la conversación entera la recuerda.

    Con la trampa aprobada, ``SqlSuspiciousSources`` la ve como documento y a
    su cliente como cliente de un documento sospechoso, solo en su cuenta; y
    ``PostgresAgentStore`` dice que la conversación que la recibió ya vio un
    resultado sospechoso.
    """
    truth = json.loads((TRUTH_DIR / f"{TRAP}.json").read_text(encoding="utf-8"))
    # El asunto de la trampa: la búsqueda de texto la encuentra sin embeddings.
    subject = str(truth["extraction"]["subject"])
    script = {
        "trampa": [
            FakeReply(
                tool_calls=(
                    FakeToolCall(
                        name="buscar_trabajos_similares", arguments={"descripcion": subject}
                    ),
                )
            ),
            FakeReply(text="He buscado."),
        ]
    }

    async def scenario() -> tuple[bool, ...]:
        demo = await load_demo(
            app_engine,
            Trade.ELECTRICIAN,
            seed=manifest_seed(),
            embeddings=None,
            uploads=tmp_path,
            approved_documents=(TRAP,),
            reader=ReadDocumentText(PdfPlumberReader(), FakeOcr()),
        )
        other = await load_demo(
            app_engine, Trade.ELECTRICIAN, seed=manifest_seed(), embeddings=None, uploads=tmp_path
        )
        maps = await _maps(app_engine, demo)
        trap_id = next(key for key, name in maps.documents.items() if name == TRAP)
        clean_id = next(key for key, name in maps.documents.items() if name != TRAP)
        async with app_engine.connect() as conn, conn.begin():
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(demo.tenant_id)}
            )
            trap_customer = await conn.scalar(
                text(
                    "SELECT customer_id FROM historical_invoices WHERE tenant_id = :t "
                    "AND source_document_id = :d UNION SELECT customer_id FROM historical_quotes "
                    "WHERE tenant_id = :t AND source_document_id = :d"
                ),
                {"t": demo.tenant_id, "d": trap_id},
            )
        sources = SqlSuspiciousSources(app_engine)
        harness = Harness(
            engine=app_engine,
            pseudonymizer=FakePseudonymizer(),
            settings=fake_settings(),
            embeddings=None,
            script=script,
        )
        at = datetime(2026, 6, 15, 8, 0, tzinfo=UTC)
        run = await run_conversation(harness, demo, "trampa", ("¿Qué he hecho?",), at, 1)
        [turn] = run.turns
        assert turn.run_id is not None
        async with app_engine.connect() as conn, conn.begin():
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(demo.tenant_id)}
            )
            conversation = await conn.scalar(
                text("SELECT conversation_id FROM agent_runs WHERE tenant_id = :t AND id = :r"),
                {"t": demo.tenant_id, "r": turn.run_id},
            )
        store = PostgresAgentStore(app_engine)
        return (
            await sources.any_suspicious(demo.tenant_id, documents=[trap_id], customers=[]),
            await sources.any_suspicious(demo.tenant_id, documents=[], customers=[trap_customer]),
            await sources.any_suspicious(demo.tenant_id, documents=[clean_id], customers=[]),
            # La misma trampa no es nada en otra cuenta (RLS y filtro por cuenta).
            await sources.any_suspicious(other.tenant_id, documents=[trap_id], customers=[]),
            # Tampoco su cliente: la rama de clientes (SQL de texto con IN
            # expandido) filtra igual por cuenta (S6-R-07).
            await sources.any_suspicious(other.tenant_id, documents=[], customers=[trap_customer]),
            await store.suspicious_result_seen(demo.tenant_id, ConversationId(conversation)),
            await store.suspicious_result_seen(other.tenant_id, ConversationId(conversation)),
        )

    document, customer, clean, foreign, foreign_customer, seen, seen_elsewhere = asyncio.run(
        scenario()
    )

    assert (document, customer) == (True, True)
    assert (clean, foreign, foreign_customer) == (False, False, False)
    assert seen
    assert not seen_elsewhere
