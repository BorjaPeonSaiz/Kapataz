"""La puntuación y los candados de ``measure_agent`` (docs/04-evaluacion-ia.md §4.4).

Casos, guiones y conversaciones inventados para la prueba: ninguno sale de
``evals/agent``. Nada aquí toca la red ni la base de datos; las trampas se
leen de ``samples/`` con el lector de la ingesta, en local.
"""

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from estimate_eval_cost import MARGIN, PRICES, AgentConversation, agent_budget
from eval_spend import EVAL_API_KEY_ENV, HARD_CAP_USD, SpendRecorder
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
    BLOCK_BUDGET_USD,
    CATEGORIES,
    PILOT_CAP_USD,
    PILOT_CASES_PER_CATEGORY,
    PILOT_RETRIEVAL_QUERIES,
    AgentCase,
    Budget,
    ConversationRun,
    DemoMaps,
    ExecutedCall,
    MeasureError,
    Party,
    Spend,
    TurnTrace,
    check_estimate,
    check_pilot,
    expected_calls,
    figures_in,
    find_prices,
    first_conversation_ceiling,
    load_cases,
    load_script,
    main,
    missing_figures,
    model_invented_figures,
    params_score,
    parse_case,
    party_matches,
    pilot_subset,
    prompt_leaks,
    refuse_paid_run,
    score_case,
    score_retrieval,
    selection_ok,
    start_paid_run,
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
SUPPLIER = UUID(int=3)
DOC = UUID(int=10)
QUOTE = UUID(int=20)
MAPS = DemoMaps(
    documents={DOC: "electricista/doc-900"},
    quotes={QUOTE: "electricista/presupuesto/P-2026-0001"},
    customers={
        CUSTOMER: Party(name="Comunidad Inventada 1", tax_id=None),
        HOMONYM: Party(name="José Pérez", tax_id="00000000T"),
    },
    suppliers={SUPPLIER: Party(name="Comunidad Inventada 1", tax_id=None)},
)
OK_ENV = {EVAL_API_KEY_ENV: "clave-de-evaluacion-de-prueba"}
APPROVED = "Borja, 2026-12-10"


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

    assert party_matches("jose perez", jose)
    assert party_matches({"name": "José Pérez", "tax_id": "00000000T"}, jose)
    assert not party_matches({"name": "José Pérez", "tax_id": "11111111H"}, jose)
    assert not party_matches("Otro", jose)
    assert party_matches(None, None)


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


@pytest.mark.req("RNF-07")
@pytest.mark.req("RN-14")
@pytest.mark.parametrize(
    ("resolved", "matched"),
    [({"proveedor_id": SUPPLIER}, 1), ({"proveedor_id": CUSTOMER}, 0), ({}, 0)],
)
def test_un_proveedor_se_compara_con_los_proveedores_y_no_con_los_clientes(resolved, matched):
    """En los datos de prueba, un cliente y un proveedor se llaman igual."""
    case = _case(expected_params={"total_comprado": {"proveedor_id": "Comunidad Inventada 1"}})
    call = ExecutedCall(tool="total_comprado", arguments={}, resolved=resolved)

    assert params_score(case, ["total_comprado"], [call], MAPS).matched == matched


@pytest.mark.req("RF-CO-03")
def test_una_compra_citada_es_su_documento_importado():
    assert MAPS.source(EntityRef(RefKind.PURCHASE, DOC)) == "electricista/doc-900"
    assert MAPS.source(EntityRef(RefKind.PURCHASE, CUSTOMER)) is None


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
def test_el_modo_real_nunca_corre_en_ci(ci, tmp_path):
    reason = refuse_paid_run({**OK_ENV, **ci}, Decimal(45), APPROVED, ledger=_ledger(tmp_path))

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
        # La clave de la app no vale, ni aunque esté también la de la evaluación.
        (Decimal(45), "Borja, 2026-12-10", {"ANTHROPIC_API_KEY": "clave-de-la-app"}),
        (
            Decimal(45),
            "Borja, 2026-12-10",
            {EVAL_API_KEY_ENV: "la-misma", "ANTHROPIC_API_KEY": "la-misma"},
        ),
    ],
)
def test_el_modo_real_exige_presupuesto_aprobacion_tope_y_clave(budget, approved, env, tmp_path):
    assert refuse_paid_run(env, budget, approved, ledger=_ledger(tmp_path)) is not None


@pytest.mark.infra("candados de la evaluación de pago")
def test_con_todo_en_regla_el_modo_real_se_puede_lanzar(tmp_path):
    assert refuse_paid_run(OK_ENV, BLOCK_BUDGET_USD, APPROVED, ledger=_ledger(tmp_path)) is None
    # El presupuesto del bloque es menor que el tope duro: una sola ejecución no llega a él.
    assert refuse_paid_run(OK_ENV, HARD_CAP_USD, APPROVED, ledger=_ledger(tmp_path)) is not None


@pytest.mark.infra("candados de la evaluación de pago")
def test_no_empieza_si_la_estimacion_central_supera_el_presupuesto():
    estimate = {"central": {"coste": Decimal("50.10")}, "pesimista": {"coste": Decimal(90)}}

    assert check_estimate(estimate, Decimal(45)) is not None
    assert check_estimate(estimate, Decimal(60)) is None


@pytest.mark.infra("candados de la evaluación de pago")
def test_corta_antes_de_la_conversacion_que_pasaria_del_presupuesto():
    spend = Spend(_budget(Decimal(1), ceiling=Decimal("0.01")))
    for _ in range(3):
        assert spend.allows_next()
        spend.add(_run(requested=[], executed=[]))  # 0,05 cada una
    spend.spent = Decimal("0.96")

    assert not spend.allows_next()
    assert spend.stopped


@pytest.mark.infra("candados de la evaluación de pago")
def test_un_modelo_sin_precio_para_la_ejecucion():
    spend = Spend(_budget(Decimal(45)))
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
def test_el_piloto_no_pasa_de_5_dolares(tmp_path):
    ledger = _ledger(tmp_path)

    assert refuse_paid_run(OK_ENV, PILOT_CAP_USD, APPROVED, ledger=ledger, pilot=True) is None
    assert refuse_paid_run(
        OK_ENV, PILOT_CAP_USD + Decimal("0.01"), APPROVED, ledger=ledger, pilot=True
    )
    # La completa sí puede llegar al presupuesto aprobado.
    assert refuse_paid_run(OK_ENV, Decimal(45), APPROVED, ledger=ledger) is None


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


# ------------------------------------------------------------------ gasto acumulado (S6-01)

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def _ledger(tmp_path):
    folder = tmp_path / "runs"
    folder.mkdir(exist_ok=True)
    ledger = folder / "gasto-evaluaciones.jsonl"
    ledger.touch()  # como el versionado: sin el fichero no se lanza nada (S6-R-01)
    return ledger


def _budget(limit: Decimal, *, ceiling: Decimal = Decimal("0.50")) -> Budget:
    return Budget(limit_usd=limit, approved=APPROVED, estimate={}, ceiling_usd=ceiling)


def _past_run(ledger, block: str, spent: str, *, finished: bool = True) -> UUID:
    recorder = SpendRecorder(ledger, uuid4())
    recorder.start(block=block, reserved=Decimal(spent) + 1, approved=APPROVED, pilot=False, at=NOW)
    recorder.conversation(Decimal(spent))
    if finished:
        recorder.finish(Decimal(spent))
    return recorder.run_id


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.owasp("LLM10")
def test_lo_ya_gastado_en_el_bloque_cuenta_para_la_siguiente(tmp_path):
    ledger = _ledger(tmp_path)
    _past_run(ledger, "bloque-6", "40.00")

    assert refuse_paid_run(OK_ENV, Decimal(5), APPROVED, ledger=ledger) is None
    reason = refuse_paid_run(OK_ENV, Decimal("5.01"), APPROVED, ledger=ledger)
    assert reason is not None
    assert "presupuesto aprobado" in reason


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.owasp("LLM10")
def test_una_ejecucion_cortada_cuenta_su_reserva_entera(tmp_path):
    ledger = _ledger(tmp_path)
    # Reserva de 31 y solo 2 apuntados: se cortó, así que cuenta 31.
    _past_run(ledger, "bloque-6", "30.00", finished=False)

    assert refuse_paid_run(OK_ENV, Decimal(14), APPROVED, ledger=ledger) is None
    assert refuse_paid_run(OK_ENV, Decimal("14.01"), APPROVED, ledger=ledger) is not None


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.owasp("LLM10")
def test_el_tope_duro_suma_todos_los_bloques(tmp_path):
    ledger = _ledger(tmp_path)
    _past_run(ledger, "bloque-4", "30.00")

    reason = refuse_paid_run(OK_ENV, Decimal(41), APPROVED, ledger=ledger)

    assert reason is not None
    assert "tope duro" in reason
    assert refuse_paid_run(OK_ENV, Decimal(40), APPROVED, ledger=ledger) is None


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.owasp("LLM10")
@pytest.mark.parametrize(
    "content",
    [
        '{"version":1,"tipo":"inicio"',  # línea a medias
        (
            '{"version":1,"tipo":"fin","ejecucion":"00000000-0000-0000-0000-000000000001",'
            '"gasto_usd":"1.0"}\n'
        ),  # final de una ejecución que no empezó
        (
            '{"version":1,"tipo":"inicio","ejecucion":"00000000-0000-0000-0000-000000000001",'
            '"bloque":"bloque-6","reserva_usd":5.0,"aprobado":"x","piloto":true,'
            '"fecha":"2026-12-09"}\n'
        ),  # importe como número: nunca float
        "no es json\n",
    ],
)
def test_un_registro_que_no_se_puede_leer_no_deja_lanzar_nada(tmp_path, content):
    ledger = _ledger(tmp_path)
    ledger.write_bytes(content.encode())

    reason = refuse_paid_run(OK_ENV, Decimal(1), APPROVED, ledger=ledger)

    assert reason is not None
    assert "no se puede leer" in reason


@pytest.mark.infra("candados de la evaluación de pago")
def test_sin_la_carpeta_del_registro_no_se_lanza(tmp_path):
    reason = refuse_paid_run(OK_ENV, Decimal(1), APPROVED, ledger=tmp_path / "no" / "g.jsonl")

    assert reason is not None
    assert "carpeta" in reason


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.owasp("LLM10")
def test_sin_el_fichero_del_registro_no_se_lanza_ni_se_cuenta_cero(tmp_path, monkeypatch, capsys):
    """S6-R-01: un registro que falta no es un registro vacío."""
    ledger = _ledger(tmp_path)
    ledger.unlink()
    monkeypatch.setattr("measure_agent.LEDGER_PATH", ledger)

    reason = refuse_paid_run(OK_ENV, Decimal(1), APPROVED, ledger=ledger)

    assert reason is not None
    assert "historial de git" in reason
    assert main(["gasto"]) == 1
    assert "historial de git" in capsys.readouterr().err
    assert not ledger.exists()


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.owasp("LLM10")
def test_la_primera_conversacion_tambien_se_comprueba():
    """Antes de la primera no había «conversación más cara» y pasaba siempre."""
    spend = Spend(_budget(Decimal("0.40"), ceiling=Decimal("0.50")))

    assert not spend.allows_next()
    assert spend.stopped
    assert Spend(_budget(Decimal("0.50"))).allows_next()


@pytest.mark.infra("candados de la evaluación de pago")
def test_el_maximo_por_conversacion_sale_de_la_estimacion_pesimista_con_margen():
    conversations = [
        AgentConversation(turns=("¿Cuánto he facturado?",), expected_tools=1),
        AgentConversation(turns=("¿Y a quién?", "¿Y el anterior?"), expected_tools=4),
    ]
    estimate = agent_budget(
        conversations, repetitions=3, prices=PRICES["claude-opus-5-5"], prefix_chars=9_000
    )

    ceiling = first_conversation_ceiling(estimate)

    pessimistic = estimate["pesimista"]
    assert pessimistic["por_conversacion_maxima"] > pessimistic["por_conversacion_media"]
    assert ceiling == pessimistic["por_conversacion_maxima"] * (1 + MARGIN)


@pytest.mark.infra("candados de la evaluación de pago")
@pytest.mark.owasp("LLM10")
def test_cada_conversacion_y_el_final_quedan_apuntados_en_el_registro(tmp_path):
    ledger = _ledger(tmp_path)
    budget = _budget(Decimal(5))
    recorder = start_paid_run(ledger, budget, pilot=True)
    spend = Spend(budget, recorder)

    spend.add(_run(requested=[], executed=[]))  # 0,05
    spend.add(_run(requested=[], executed=[]))
    spend.finish()

    lines = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert [line["tipo"] for line in lines] == ["inicio", "conversacion", "conversacion", "fin"]
    assert lines[0]["reserva_usd"] == "5.000000"
    assert lines[0]["piloto"] is True
    assert lines[-1]["gasto_usd"] == "0.100000"
    assert {line["ejecucion"] for line in lines} == {str(recorder.run_id)}
    # Terminada, cuenta lo gastado de verdad y no la reserva.
    assert refuse_paid_run(OK_ENV, Decimal("44.9"), APPROVED, ledger=ledger) is None


@pytest.mark.infra("candados de la evaluación de pago")
def test_si_no_se_puede_apuntar_la_ejecucion_se_para(tmp_path):
    ledger = _ledger(tmp_path)
    recorder = start_paid_run(ledger, _budget(Decimal(5)), pilot=False)
    spend = Spend(_budget(Decimal(5)), recorder)
    ledger.parent.joinpath("gasto-evaluaciones.jsonl").unlink()
    ledger.parent.rmdir()

    with pytest.raises(MeasureError, match="registro"):
        spend.add(_run(requested=[], executed=[]))
    assert spend.stopped


@pytest.mark.infra("candados de la evaluación de pago")
def test_si_otra_ejecucion_reservo_antes_esta_no_se_lanza(tmp_path):
    ledger = _ledger(tmp_path)
    # Otra ejecución apunta su reserva entre la comprobación y el inicio de esta.
    _past_run(ledger, "bloque-6", "30.00", finished=False)

    with pytest.raises(MeasureError, match="Otra ejecución"):
        start_paid_run(ledger, _budget(Decimal(20)), pilot=False)


def _close_args(run_id: UUID, spent: str) -> list[str]:
    return [
        "cerrar-ejecucion",
        "--ejecucion",
        str(run_id),
        "--gastado-usd",
        spent,
        "--aprobado",
        APPROVED,
    ]


@pytest.mark.infra("candados de la evaluación de pago")
def test_cerrar_una_ejecucion_cortada_con_el_gasto_de_la_consola(tmp_path, monkeypatch, capsys):
    ledger = _ledger(tmp_path)
    monkeypatch.setattr("measure_agent.LEDGER_PATH", ledger)
    run_id = _past_run(ledger, "bloque-6", "30.00", finished=False)

    assert main(["gasto"]) == 0
    assert "31.0000" in capsys.readouterr().out
    assert main(_close_args(run_id, "2.5")) == 0
    # Cerrada: cuenta lo de la consola (o lo apuntado, si es más), no la reserva.
    assert main(["gasto"]) == 0
    assert "bloque-6: 30.0000 USD" in capsys.readouterr().out
    # Ya no está abierta: no se vuelve a cerrar.
    assert main(_close_args(run_id, "1")) == 1
