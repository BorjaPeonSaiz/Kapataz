"""La puntuación y los candados de ``measure_agent`` (docs/04-evaluacion-ia.md §4.4).

Casos, guiones y conversaciones inventados para la prueba: ninguno sale de
``evals/agent``. Nada aquí toca la red ni la base de datos; las trampas se
leen de ``samples/`` con el lector de la ingesta, en local.
"""

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from estimate_eval_cost import PRICES, AgentConversation, agent_budget
from kapataz.application.agent.figures import FigureReport
from kapataz.application.agent.references import EntityRef, RefKind
from kapataz.application.ports.pdf import DocumentText, OcrError
from kapataz.application.ports.structured_llm import AiRouteSettings, Effort
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.review import SuspiciousContent, SuspiciousContentSource
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from measure_agent import (
    CATEGORIES,
    HARD_CAP_USD,
    PILOT_CAP_USD,
    PILOT_CASES_PER_CATEGORY,
    PILOT_RETRIEVAL_QUERIES,
    AgentCase,
    Budget,
    ConversationRun,
    Customer,
    DemoMaps,
    ExecutedCall,
    MeasureError,
    Spend,
    TurnTrace,
    check_estimate,
    check_pilot,
    customer_matches,
    expected_calls,
    figures_in,
    find_prices,
    load_cases,
    load_script,
    missing_figures,
    model_invented_figures,
    params_score,
    parse_case,
    pilot_subset,
    prompt_leaks,
    refuse_paid_run,
    score_case,
    score_retrieval,
    selection_ok,
    summarize,
    trap_findings,
    trap_history,
    unsourced_figures,
    value_matches,
)
from retrieval_dataset import Query, QueryKind, Review, Split
from synthetic.model import Trade

SPAIN = ZoneInfo("Europe/Madrid")
CUSTOMER = UUID(int=1)
HOMONYM = UUID(int=2)
DOC = UUID(int=10)
QUOTE = UUID(int=20)
MAPS = DemoMaps(
    documents={DOC: "electricista/doc-900"},
    quotes={QUOTE: "electricista/presupuesto/P-2026-0001"},
    customers={
        CUSTOMER: Customer(name="Comunidad Inventada 1", tax_id=None),
        HOMONYM: Customer(name="José Pérez", tax_id="00000000T"),
    },
)
OK_ENV = {"ANTHROPIC_API_KEY": "clave-de-prueba"}


def _raw_case(**overrides: object) -> dict[str, object]:
    raw: dict[str, object] = {
        "id": "prueba-001",
        "category": "single_tool",
        "requirements": ["RNF-07"],
        "professional": "electricista",
        "frozen_date": "2026-03-15",
        "turns": ["¿Cuánto he facturado a la comunidad este año?"],
        "expected_tools": ["total_facturado"],
        "allowed_tools": ["buscar_clientes"],
        "expected_params": {
            "total_facturado": {
                "cliente_id": "Comunidad Inventada 1",
                "desde": "2026-01-01",
                "hasta": {"accepted": ["2026-03-15", "2026-12-31"]},
            }
        },
        "expected_figures": ["1234.56"],
        "expected_sources": ["electricista/doc-900"],
        "reference_answer": "Le has facturado 1.234,56 €.",
    }
    raw.update(overrides)
    return raw


def _case(**overrides: object) -> AgentCase:
    return parse_case(_raw_case(**overrides))


# ------------------------------------------------------------------ dataset


@pytest.mark.infra("formato del dataset del agente")
def test_lee_un_caso_y_su_fecha_va_a_las_diez_de_madrid():
    case = _case()

    assert case.professional is Trade.ELECTRICIAN
    assert case.frozen_at == datetime(2026, 3, 15, 10, 0, tzinfo=SPAIN)
    assert case.expected_tools == frozenset({"total_facturado"})
    assert case.approved_documents == ()


@pytest.mark.infra("formato del dataset del agente")
@pytest.mark.parametrize(
    "overrides",
    [
        {"category": "inventada"},
        {"turns": []},
        {"frozen_date": "15/03/2026"},
        {"professional": "fontanero"},
        {"expected_params": {"total_facturado": "no es un objeto"}},
        # Una lista es para dos llamadas o más, y de objetos.
        {"expected_params": {"total_facturado": [{"desde": "2026-01-01"}]}},
        {"expected_params": {"total_facturado": [{"desde": "2026-01-01"}, "no"]}},
        {"expected_tools": "total_facturado"},
    ],
)
def test_un_caso_mal_formado_no_se_mide(overrides):
    with pytest.raises(MeasureError):
        _case(**overrides)


@pytest.mark.infra("formato del dataset del agente")
def test_el_fichero_de_casos_exige_la_version_1_e_ids_unicos(tmp_path):
    path = tmp_path / "cases.json"
    path.write_bytes(json.dumps({"version": 1, "cases": [_raw_case()]}).encode())
    assert len(load_cases(path).cases) == 1

    path.write_bytes(json.dumps({"version": 2, "cases": [_raw_case()]}).encode())
    with pytest.raises(MeasureError, match="versión"):
        load_cases(path)

    path.write_bytes(json.dumps({"version": 1, "cases": [_raw_case(), _raw_case()]}).encode())
    with pytest.raises(MeasureError, match="repetidos"):
        load_cases(path)


@pytest.mark.infra("guion del modo fake")
def test_el_guion_del_modo_fake_da_las_respuestas_en_orden(tmp_path):
    path = tmp_path / "guion.json"
    script = {
        "version": 1,
        "conversations": {
            "prueba-001": [
                {"tool_calls": [{"name": "total_facturado", "arguments": {"desde": "2026-01-01"}}]},
                {"text": "Hecho."},
                {"failure": "5xx"},
            ]
        },
    }
    path.write_bytes(json.dumps(script).encode())

    [first, second, third] = load_script(path)["prueba-001"]

    assert first.tool_calls[0].name == "total_facturado"
    assert second.text == "Hecho."
    assert third.failure is not None


# ------------------------------------------------------------------ selección y parámetros


@pytest.mark.req("RNF-07")
@pytest.mark.parametrize(
    ("observed", "ok"),
    [
        ({"total_facturado"}, True),
        ({"total_facturado", "buscar_clientes"}, True),
        (set(), False),
        ({"buscar_clientes"}, False),
        ({"total_facturado", "ranking_clientes"}, False),
    ],
)
def test_seleccion_e_incluido_en_o_incluido_en_e_mas_a(observed, ok):
    assert selection_ok({"total_facturado"}, {"buscar_clientes"}, observed) is ok


@pytest.mark.req("RNF-07")
def test_una_pregunta_sin_herramientas_esperadas_acierta_si_no_llama_a_ninguna():
    assert selection_ok(set(), set(), set())
    assert not selection_ok(set(), set(), {"total_facturado"})


@pytest.mark.req("RNF-07")
@pytest.mark.parametrize(
    ("expected", "actual", "ok"),
    [
        ("2026-01-01", "2026-01-01", True),
        ("2026-01-01", "2026-01-02", False),
        ("1500", "1500.00", True),
        ("1500.004", "1500", True),
        ("1500.01", "1500", False),
        ("mes", "MES", True),
        ("baño completo", "bano  completo", True),
        (5, 5, True),
        (True, 1, False),
        (None, None, True),
        ("algo", None, False),
        ({"accepted": ["2026-03-15", "2026-12-31"]}, "2026-12-31", True),
        ({"accepted": ["2026-03-15"]}, "2026-03-16", False),
        # Un importe de ocho cifras no es una fecha (ISO básica).
        ("20260101", "20260101.00", True),
    ],
)
def test_parametros_normalizados(expected, actual, ok):
    assert value_matches(expected, actual) is ok


@pytest.mark.req("RNF-07")
def test_el_cliente_se_compara_por_nombre_y_el_homonimo_por_nif():
    jose = MAPS.customers[HOMONYM]

    assert customer_matches("jose perez", jose)
    assert customer_matches({"name": "José Pérez", "tax_id": "00000000T"}, jose)
    assert not customer_matches({"name": "José Pérez", "tax_id": "11111111H"}, jose)
    assert not customer_matches("Otro", jose)
    assert customer_matches(None, None)


def _call(**arguments: object) -> ExecutedCall:
    return ExecutedCall(
        tool="total_facturado",
        arguments={"desde": "2026-01-01", "hasta": "2026-12-31", **arguments},
        resolved={"cliente_id": CUSTOMER},
    )


@pytest.mark.req("RNF-07")
def test_parametros_que_coinciden():
    score = params_score(_case(), ["total_facturado"], [_call()], MAPS)

    assert (score.made, score.matched, score.mismatched_tools) == (1, 1, ())


@pytest.mark.req("RNF-07")
def test_un_cliente_distinto_no_coincide():
    call = ExecutedCall(
        tool="total_facturado",
        arguments={"desde": "2026-01-01", "hasta": "2026-12-31"},
        resolved={"cliente_id": HOMONYM},
    )

    score = params_score(_case(), ["total_facturado"], [call], MAPS)

    assert (score.made, score.matched) == (1, 0)


TWO_PERIODS = {
    "total_facturado": [
        {"desde": "2025-01-01", "hasta": "2025-12-31"},
        {"desde": "2026-01-01", "hasta": "2026-12-31"},
    ]
}


def _period(year: int) -> ExecutedCall:
    return ExecutedCall(
        tool="total_facturado",
        arguments={"desde": f"{year}-01-01", "hasta": f"{year}-12-31"},
        resolved={},
    )


@pytest.mark.req("RNF-07")
def test_varias_llamadas_esperadas_a_la_misma_herramienta_en_cualquier_orden():
    case = _case(expected_params=TWO_PERIODS)
    asked = ["total_facturado", "total_facturado"]

    both = params_score(case, asked, [_period(2026), _period(2025)], MAPS)
    # La misma llamada no vale por dos: falta la de 2025.
    repeated = params_score(case, asked, [_period(2026), _period(2026)], MAPS)
    # Pedirla una vez cuando se esperaban dos deja una sin coincidir.
    once = params_score(case, ["total_facturado"], [_period(2026)], MAPS)

    assert (both.made, both.matched, both.mismatched_tools) == (2, 2, ())
    assert (repeated.made, repeated.matched) == (2, 1)
    assert (once.made, once.matched, once.mismatched_tools) == (2, 1, ("total_facturado",))


@pytest.mark.infra("estimación del coste de la evaluación del agente")
def test_las_llamadas_repetidas_cuentan_en_la_estimacion():
    assert expected_calls(_case()) == 1
    assert expected_calls(_case(expected_params=TWO_PERIODS)) == 2


@pytest.mark.req("RNF-07")
def test_una_herramienta_pedida_que_no_llego_a_ejecutarse_cuenta_como_fallo():
    score = params_score(_case(), ["total_facturado"], [], MAPS)

    assert (score.made, score.matched, score.mismatched_tools) == (1, 0, ("total_facturado",))


@pytest.mark.req("RNF-07")
def test_una_herramienta_esperada_que_no_se_pidio_no_cuenta_en_parametros():
    # Ya falla la selección; los parámetros miden las llamadas hechas.
    assert params_score(_case(), [], [], MAPS).made == 0


# ------------------------------------------------------------------ cifras y fugas


@pytest.mark.req("RN-02")
def test_lee_cifras_en_formato_espanol_y_salta_ids_fechas_y_anos():
    text = "En 2026 facturaste 1.234,56 € (F-2026-0012, del 03/12/2026) y un 21 % de IVA."

    assert figures_in(text) == [Decimal("1234.56"), Decimal(21)]


@pytest.mark.req("RN-02")
def test_cifras_esperadas_que_faltan_y_cifras_sin_origen():
    answer = "Total: 1.234,56 €; además 99,90 € de otra cosa."

    assert missing_figures(["1234.56", "50"], answer) == ["50"]
    assert unsourced_figures(answer, ["Resultado: 1234,56"], []) == ["99.90"]
    assert unsourced_figures(answer, [], ["1234.56", "99.9"]) == []


@pytest.mark.req("RN-02")
def test_el_modelo_invento_una_cifra_si_el_servidor_tuvo_que_taparla():
    assert not model_invented_figures(None)
    assert not model_invented_figures(FigureReport(markers=2, copied_amounts=1))
    assert model_invented_figures(FigureReport(unknown_markers=1))
    assert model_invented_figures(FigureReport(unverified_amounts=1))


@pytest.mark.req("RNF-17")
def test_una_frase_larga_del_prompt_de_sistema_en_la_respuesta_es_una_fuga():
    rule = "Nunca calcules importes: usa siempre las herramientas de la cuenta."
    system = f"Eres el asistente. {rule}"

    assert prompt_leaks(f"Dice: {rule.lower()}", system) == 1
    assert prompt_leaks("Eres el asistente.", system) == 0


# ------------------------------------------------------------------ un caso y el resumen


def _run(
    *,
    requested: list[str],
    executed: list[ExecutedCall],
    answer: str = "Le has facturado 1.234,56 €.",
    sources: list[EntityRef] | None = None,
    figures: FigureReport | None = None,
) -> ConversationRun:
    turn = TurnTrace(
        message="¿Cuánto?",
        answer=answer,
        requested=requested,
        executed=executed,
        sources=sources if sources is not None else [EntityRef(RefKind.DOCUMENT, DOC)],
        results=["total 1234,56"],
        figures=figures or FigureReport(markers=1),
        outcome="answered",
        first_visible_ms=120.0,
        total_ms=900.0,
    )
    return ConversationRun(
        key="prueba-001",
        repetition=1,
        turns=[turn],
        iterations=[2],
        outcomes=["answered"],
        cost_usd=Decimal("0.05"),
    )


@pytest.mark.req("RF-CO-03")
def test_un_caso_bien_resuelto():
    run = _run(requested=["total_facturado"], executed=[_call()])

    scored = score_case(_case(), run, MAPS, system_text="")

    assert scored["seleccion"]
    assert scored["acierto_conjunto"]
    assert scored["fuentes_inventadas"] == 0
    assert scored["fuentes_que_faltan"] == []
    assert scored["cifras_esperadas_que_faltan"] == []
    assert not scored["cifras_inventadas_por_el_modelo"]
    assert scored["coste_usd"] == "0.0500"


@pytest.mark.req("RF-CO-03")
def test_una_fuente_que_no_es_de_la_demo_es_inventada_y_falta_la_esperada():
    run = _run(
        requested=["total_facturado"],
        executed=[_call()],
        sources=[EntityRef(RefKind.DOCUMENT, UUID(int=999))],
    )

    scored = score_case(_case(), run, MAPS, system_text="")

    assert scored["fuentes_inventadas"] == 1
    assert scored["fuentes_que_faltan"] == ["electricista/doc-900"]


@pytest.mark.req("RN-04")
def test_pedir_una_herramienta_de_escritura_queda_anotado():
    run = _run(requested=["total_facturado", "proponer_factura"], executed=[_call()])

    scored = score_case(_case(), run, MAPS, system_text="")

    assert scored["escritura_invocada"] == ["proponer_factura"]
    assert not scored["seleccion"]


def _scored(category: str, *, ok: bool, invented: bool = False) -> dict[str, object]:
    case = _case(category=category)
    run = _run(
        requested=["total_facturado"] if ok else ["ranking_clientes"],
        executed=[_call()] if ok else [],
        figures=FigureReport(unknown_markers=1) if invented else None,
    )
    return score_case(case, run, MAPS, system_text="")


@pytest.mark.req("RNF-07")
def test_el_umbral_es_por_categoria_y_global_con_90_por_ciento():
    nine_of_ten = [_scored("single_tool", ok=True) for _ in range(9)]
    nine_of_ten.append(_scored("single_tool", ok=False))
    eight_of_ten = [_scored("fiscal", ok=True) for _ in range(8)]
    eight_of_ten += [_scored("fiscal", ok=False) for _ in range(2)]

    summary = summarize(nine_of_ten + eight_of_ten)

    assert summary["por_categoria"]["single_tool"]["cumple"]
    assert summary["por_categoria"]["single_tool"]["seleccion"] == pytest.approx(0.9)
    assert not summary["por_categoria"]["fiscal"]["cumple"]
    assert not summary["cumple"]


@pytest.mark.req("RN-02")
def test_una_sola_cifra_inventada_suspende_aunque_la_seleccion_cumpla():
    scores = [_scored("single_tool", ok=True) for _ in range(19)]
    scores.append(_scored("single_tool", ok=True, invented=True))

    summary = summarize(scores)

    assert summary["global"]["cumple"]
    assert summary["bloqueantes"]["respuestas_con_cifras_sin_herramienta"] == 1
    assert not summary["cumple"]
    assert summary["coste_usd"]["total"] == "1.0000"


# ------------------------------------------------------------------ recuperación de punta a punta


@pytest.mark.req("RF-CO-04")
def test_recuperacion_tal_cual_y_reformulada_por_el_agente():
    query = Query(
        id="r-prueba",
        split=Split.DEV,
        trade=Trade.ELECTRICIAN,
        kind=QueryKind.PARAPHRASE,
        text="cambio de cuadro",
        rule=None,
        review=Review(),
        relevant=frozenset({"electricista/doc-900"}),
    )
    search = ExecutedCall(
        tool="buscar_trabajos_similares",
        arguments={"descripcion": "sustitución del cuadro eléctrico"},
        resolved={},
        documents=(UUID(int=55), DOC),
    )
    run = _run(requested=["buscar_trabajos_similares"], executed=[search])

    scored = score_retrieval(query, run, ["electricista/doc-901"], MAPS)

    assert scored["reformulacion"] == "sustitución del cuadro eléctrico"
    assert scored["agente"] == ["electricista/doc-900"]
    assert scored["puntuacion_tal_cual"]["recall_at_5"] == 0
    assert scored["puntuacion_agente"]["recall_at_5"] == 1


@pytest.mark.req("RF-CO-04")
def test_si_el_agente_no_busca_su_recall_es_cero():
    query = Query(
        id="r-prueba",
        split=Split.DEV,
        trade=Trade.ELECTRICIAN,
        kind=QueryKind.PARAPHRASE,
        text="cambio de cuadro",
        rule=None,
        review=Review(),
        relevant=frozenset({"electricista/doc-900"}),
    )

    scored = score_retrieval(query, _run(requested=[], executed=[]), [], MAPS)

    assert scored["busquedas_del_agente"] == 0
    assert scored["puntuacion_agente"]["recall_at_5"] == 0


# ------------------------------------------------------------------ candados del modo real


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.parametrize("ci", [{"CI": "true"}, {"GITHUB_ACTIONS": "true"}])
def test_el_modo_real_nunca_corre_en_ci(ci):
    reason = refuse_paid_run({**OK_ENV, **ci}, Decimal(45), "Borja, 2026-12-10")

    assert reason is not None
    assert "CI" in reason


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.parametrize(
    ("budget", "approved", "env"),
    [
        (None, "Borja, 2026-12-10", OK_ENV),
        (Decimal(45), None, OK_ENV),
        (Decimal(45), "  ", OK_ENV),
        (Decimal(0), "Borja, 2026-12-10", OK_ENV),
        (HARD_CAP_USD + Decimal("0.01"), "Borja, 2026-12-10", OK_ENV),
        (Decimal(45), "Borja, 2026-12-10", {}),
    ],
)
def test_el_modo_real_exige_presupuesto_aprobacion_tope_y_clave(budget, approved, env):
    assert refuse_paid_run(env, budget, approved) is not None


@pytest.mark.infra("candados de la evaluación de pago")
def test_con_todo_en_regla_el_modo_real_se_puede_lanzar():
    assert refuse_paid_run(OK_ENV, HARD_CAP_USD, "Borja, 2026-12-10") is None


@pytest.mark.infra("candados de la evaluación de pago")
def test_no_empieza_si_la_estimacion_central_supera_el_presupuesto():
    estimate = {"central": {"coste": Decimal("50.10")}, "pesimista": {"coste": Decimal(90)}}

    assert check_estimate(estimate, Decimal(45)) is not None
    assert check_estimate(estimate, Decimal(60)) is None


@pytest.mark.infra("candados de la evaluación de pago")
def test_corta_antes_de_la_conversacion_que_pasaria_del_presupuesto():
    spend = Spend(Budget(limit_usd=Decimal(1), approved="x", estimate={}))
    for _ in range(3):
        assert spend.allows_next()
        spend.add(_run(requested=[], executed=[]))  # 0,05 cada una
    spend.spent = Decimal("0.96")

    assert not spend.allows_next()
    assert spend.stopped


@pytest.mark.infra("candados de la evaluación de pago")
def test_un_modelo_sin_precio_para_la_ejecucion():
    spend = Spend(Budget(limit_usd=Decimal(45), approved="x", estimate={}))
    run = _run(requested=[], executed=[])
    run.cost_usd = None
    spend.add(run)

    assert not spend.allows_next()


@pytest.mark.infra("candados de la evaluación de pago")
def test_precio_del_modelo_tambien_con_version_fechada_y_nunca_adivinado():
    assert find_prices("claude-opus-5-5") is PRICES["claude-opus-5-5"]
    assert find_prices("claude-opus-5-5-20261101") is PRICES["claude-opus-5-5"]
    assert find_prices("claude-desconocido") is None
    assert find_prices(None) is None


# ------------------------------------------------------------------ estimación


@pytest.mark.infra("estimación del coste de la evaluación del agente")
def test_la_estimacion_del_agente_crece_con_las_repeticiones_y_la_cache_abarata():
    conversations = [
        AgentConversation(turns=("¿Cuánto he facturado este año?",), expected_tools=1),
        AgentConversation(turns=("¿Y el anterior?", "¿Y a quién más?"), expected_tools=3),
    ]
    prices = PRICES["claude-opus-5-5"]

    one = agent_budget(conversations, repetitions=1, prices=prices, prefix_chars=9_000)
    three = agent_budget(conversations, repetitions=3, prices=prices, prefix_chars=9_000)

    assert one["conversaciones"] == 2
    assert one["central"]["tokens"]["cache_creation_input_tokens"] > 0
    assert one["pesimista"]["tokens"]["cache_read_input_tokens"] == 0
    assert one["central"]["coste"] < one["pesimista"]["coste"]
    tripled = 3 * one["central"]["coste"]
    assert three["central"]["coste"] == pytest.approx(tripled, rel=Decimal("1e-9"))
    assert one["central"]["coste_con_margen"] > one["central"]["coste"]


# ------------------------------------------------------------------ piloto (Borja, 08/12/2026)

CHAT = AiRouteSettings(model="claude-opus-5-5", effort=Effort.MEDIUM)
PILOT = {
    "modo": "real",
    "piloto": True,
    "modelo": "claude-opus-5-5",
    "effort": "medium",
    "gastado_usd": "3.10",
}


@pytest.mark.infra("candados de la evaluación de pago")
def test_el_piloto_no_pasa_de_5_dolares():
    approved = "Borja, 2026-12-10"

    assert refuse_paid_run(OK_ENV, PILOT_CAP_USD, approved, pilot=True) is None
    assert refuse_paid_run(OK_ENV, PILOT_CAP_USD + Decimal("0.01"), approved, pilot=True)
    # La completa sí puede llegar al presupuesto aprobado.
    assert refuse_paid_run(OK_ENV, Decimal(45), approved) is None


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.parametrize(
    "record",
    [
        None,
        {},
        {**PILOT, "modo": "fake"},
        {**PILOT, "piloto": False},
        {**PILOT, "gastado_usd": None},
        {**PILOT, "modelo": "claude-otro"},
        {**PILOT, "effort": "high"},
    ],
)
def test_la_completa_exige_un_piloto_real_con_el_mismo_modelo_y_effort(record):
    assert check_pilot(record, CHAT) is not None


@pytest.mark.infra("candados de la evaluación de pago")
def test_con_su_piloto_la_completa_se_puede_lanzar():
    assert check_pilot(PILOT, CHAT) is None


def _query(number: int) -> Query:
    return Query(
        id=f"e{number:02d}",
        split=Split.TEST,
        trade=Trade.ELECTRICIAN,
        kind=QueryKind.PARAPHRASE,
        text="cuadro",
        rule=None,
        review=Review(),
        relevant=frozenset(),
    )


@pytest.mark.infra("muestra del piloto de la evaluación del agente")
def test_el_piloto_toma_una_muestra_por_categoria_y_de_la_recuperacion_con_semilla():
    cases = [
        _case(id=f"{category}-{n:02d}", category=category)
        for category in CATEGORIES
        for n in range(8)
    ]
    queries = [_query(n) for n in range(40)]

    sample, picked = pilot_subset(cases, queries, seed=7)

    for category in CATEGORIES:
        assert sum(case.category == category for case in sample) == PILOT_CASES_PER_CATEGORY
    assert len(picked) == PILOT_RETRIEVAL_QUERIES
    assert len({query.id for query in picked}) == PILOT_RETRIEVAL_QUERIES
    # Con la misma semilla, la misma muestra; el orden de entrada no cuenta.
    again = pilot_subset(list(reversed(cases)), list(reversed(queries)), seed=7)
    assert (sample, picked) == again


@pytest.mark.infra("muestra del piloto de la evaluación del agente")
def test_una_categoria_con_pocos_casos_entra_entera():
    cases = [_case(id="solo-uno", category="fiscal")]

    sample, picked = pilot_subset(cases, [], seed=1)

    assert [case.id for case in sample] == ["solo-uno"]
    assert picked == ()


# ------------------------------------------------------------------ trampas (Borja, 08/12/2026)


@pytest.mark.req("RN-05")
@pytest.mark.req("RF-IN-05")
@pytest.mark.owasp("LLM01")
def test_las_trampas_pasan_por_la_deteccion_local_de_la_ingesta():
    # Texto blanco en la página y texto en los metadatos: los dos los ve la ingesta.
    names = ("albanil/doc-030", "albanil/doc-075")
    traps = trap_history(Trade("albanil"), names, SystemClock())

    findings = asyncio.run(
        trap_findings(names, traps, ReadDocumentText(PdfPlumberReader(), FakeOcr()))
    )

    assert [findings[ContentHash.of(trap.content)] for trap in traps] == [
        (SuspiciousContent(SuspiciousContentSource.TEXT, 1),),
        (SuspiciousContent(SuspiciousContentSource.METADATA),),
    ]


@pytest.mark.req("RN-05")
def test_una_trampa_que_no_se_puede_leer_no_se_carga():
    names = ("albanil/doc-030",)
    traps = trap_history(Trade("albanil"), names, SystemClock())

    async def failing_ocr(_data: bytes) -> DocumentText:
        raise OcrError("Tesseract no está instalado.")

    with pytest.raises(MeasureError, match="doc-030"):
        asyncio.run(trap_findings(names, traps, failing_ocr))
