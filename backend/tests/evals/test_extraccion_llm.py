"""Evaluación 4.1 de docs/04: extracción y clasificación con Claude real (``pytest -m llm``).

NUNCA en CI (ADR-008). Cuesta dinero: antes de lanzarla se estima el coste
(``tools/estimate_eval_cost.py``, docs/04 §3.7) y Borja lo aprueba. Cómo
prepararla y lanzarla: ``backend/tests/evals/README.md``.

Variables (sin las obligatorias, se salta; con un valor inválido, falla antes
de gastar nada):

- ``KAPATAZ_EVAL_ANTHROPIC_API_KEY``: la clave del espacio de trabajo de
  evaluación, solo en la terminal de quien evalúa (la misma variable que
  ``measure_agent``). Nunca la de la app: si coincide con
  ``ANTHROPIC_API_KEY``, se niega.
- ``KAPATAZ_EVAL_DATABASE_URL``: la base de datos de evaluación desechable
  (con «eval» en el nombre), con el modelo y el ``effort`` de cada ruta en
  ``platform_settings``, escritos como lo haría el superadministrador. El
  arnés no fija ningún modelo ni ``effort`` (docs/04 §2.3): solo lee.
- ``KAPATAZ_EVAL_EFFORT``: el nivel que se quiere evaluar. Si no coincide con
  el de ``platform_settings`` en clasificación y extracción, falla sin llamar.
- ``KAPATAZ_EVAL_APPROVED``: la fecha de la aprobación del coste (AAAA-MM-DD).
- ``KAPATAZ_EVAL_MAX_USD``: tope de gasto de la ejecución; al alcanzarlo no
  empieza ningún documento más y la ejecución queda como parcial. Una llamada
  de un modelo sin precio en ``PRICES`` lo agota (fallo cerrado). Es también
  lo que la ejecución reserva en el registro acumulado de gasto (abajo).
- ``KAPATAZ_EVAL_OUTPUT``: el JSON de la ejecución, fuera del repositorio o
  en una carpeta que git ignore. Al lado quedan las grabaciones
  (``<nombre>.repN.calls.jsonl``) de ``RecordingLlm``.
- Opcionales: ``KAPATAZ_EVAL_REPETITIONS`` (3; 1 en el barrido de docs/04
  §4.5), ``KAPATAZ_EVAL_VARIANT`` (``seudonimizado`` o ``sin_seudonimos``),
  ``KAPATAZ_EVAL_LIMIT`` (los N primeros documentos: prueba corta),
  ``KAPATAZ_EVAL_ORDER_SEED``, ``KAPATAZ_EVAL_CONCURRENCY`` (4),
  ``KAPATAZ_EVAL_ESTIMATE_USD`` (la estimación aprobada, para el registro) y
  ``KAPATAZ_EVAL_ALLOW_DIRTY=1`` (evaluar con cambios sin confirmar; queda
  anotado y la ejecución no vale como oficial).
- ``KAPATAZ_EVAL_REPLAY``: el JSON de una ejecución anterior. Vuelve a
  puntuar sus grabaciones con ``ReplayingLlm``, sin clave, sin base de datos
  y sin coste. Solo necesita además ``KAPATAZ_EVAL_OUTPUT``.

**Gasto acumulado** (S6-01; ``tools/eval_spend.py``): como ``measure_agent``,
antes de nada se consulta ``backend/runs/gasto-evaluaciones.jsonl``. Si lo ya
gastado en el Bloque 4 más ``KAPATAZ_EVAL_MAX_USD`` pasa de su presupuesto
aprobado (``extraction_eval.BLOCK_BUDGET_USD``), o lo ya gastado en todo el
registro más ``KAPATAZ_EVAL_MAX_USD`` pasa del tope duro común
(``eval_spend.HARD_CAP_USD``), falla sin llamar. También si el registro falta
(se recupera de git, nunca se crea vacío), no se puede leer o su carpeta no
existe (en el contenedor, ``backend/runs`` sin montar con escritura). Antes
de la primera llamada se apunta la reserva, en cuanto termina cada documento
su coste, y al final el total. Si el registro
no se puede escribir, no empieza ningún documento más y la ejecución falla;
sin su apunte final, cuenta su reserva entera hasta que alguien apunta el
gasto real con ``measure_agent.py cerrar-ejecucion``. Las reproducciones y
las combinaciones no gastan ni tocan el registro.

Recorre el camino de producción (lector, OCR, Presidio, Claude, restitución y
validación del dominio) con la cuenta en su primera importación. Las métricas
y el registro son los de docs/04 §4.1 y §5 (``extraction_eval``). Los umbrales
son los del plan y los que decidió Borja el 29/11/2026 (docs/04 §4.1); si no
se alcanzan, se informa y no se tocan (docs/04 §2.4).

El contenido de ``samples/`` y ``evals/`` es dato de prueba no confiable.
"""

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from estimate_eval_cost import PRICES, ModelPrices
from eval_spend import EVAL_API_KEY_ENV, SpendRecorder, SpendRefusedError
from kapataz.application.ports.pseudonymizer import PseudonymizerPort
from kapataz.application.ports.structured_llm import (
    AiRouteSettings,
    Effort,
    LlmRoute,
    StructuredLlmPort,
)
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.llm.claude_structured import ClaudeStructuredLlm
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.persistence.database import create_engine
from kapataz.infrastructure.persistence.platform_settings import SqlAiSettings
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from measure_ingestion import _build_accounts, _load_truths
from tests.evals.extraction_eval import (
    RNF05_MAX_SECONDS,
    RNF05_SECONDS,
    RNF06_THRESHOLD,
    SPEND_BLOCK,
    DocumentResult,
    EvalConfig,
    RunOptions,
    RunSetup,
    Spend,
    classification_verdict,
    combine_reports,
    confidence_verdict,
    dataset_state,
    find_prices,
    git_state,
    load_cases,
    paid_run_refusal,
    parse_config,
    repetition_metrics,
    run_record,
    run_repetition,
    start_paid_run,
    write_report,
    write_report_json,
)
from tests.evals.identity_pseudonymizer import IdentityPseudonymizer
from tests.evals.recording_llm import ReplayingLlm

pytestmark = [
    pytest.mark.llm,
    pytest.mark.req("RNF-06"),
    pytest.mark.req("RF-IN-02"),
    pytest.mark.req("RF-IN-04"),
    pytest.mark.req("RF-IN-05"),
]

ROUTES = (LlmRoute.CHAT, LlmRoute.CLASSIFICATION, LlmRoute.EXTRACTION)


@dataclass
class Evaluation:
    report: dict[str, Any]
    variant: str
    replay: bool

    @property
    def repetitions(self) -> list[dict[str, Any]]:
        return [item["metricas"] for item in self.report["repeticiones"]]

    @property
    def official(self) -> bool:
        """Cuenta para los umbrales: todo el dataset, con seudónimos y sin cortes por el tope."""
        return not self.report["parcial"] and self.variant == "seudonimizado"


def _settings_from_record(record: dict[str, Any]) -> dict[LlmRoute, AiRouteSettings | None]:
    stored = record["platform_settings"]
    return {
        route: None
        if stored.get(route.value) is None
        else AiRouteSettings(stored[route.value]["modelo"], Effort(stored[route.value]["effort"]))
        for route in ROUTES
    }


async def _read_settings(config: EvalConfig) -> dict[LlmRoute, AiRouteSettings | None]:
    """Lee ``platform_settings`` y comprueba que es lo que se quiere evaluar, antes de gastar."""
    assert config.database_url is not None
    engine = create_engine(config.database_url)
    try:
        port = SqlAiSettings(engine)
        settings = {route: await port.for_route(route) for route in ROUTES}
    finally:
        await engine.dispose()
    used = [settings[LlmRoute.CLASSIFICATION], settings[LlmRoute.EXTRACTION]]
    if any(value is None for value in used):
        pytest.fail(
            "platform_settings no tiene el modelo o el effort de clasificación y extracción."
        )
    if {value.effort.value for value in used if value} != {config.effort}:
        pytest.fail("El effort de platform_settings no es el de KAPATAZ_EVAL_EFFORT.")
    if len({value.model for value in used if value}) != 1:
        pytest.fail("Clasificación y extracción tienen modelos distintos en platform_settings.")
    return settings


async def _prepare(
    config: EvalConfig,
) -> tuple[dict[str, Any] | None, dict[LlmRoute, AiRouteSettings | None], ModelPrices]:
    """Todo lo que se comprueba antes de gastar: dataset, árbol de git, ajustes y precios."""
    if not dataset_state()["verificado"]:
        pytest.fail(
            "El dataset no coincide con su manifiesto: los resultados no serían comparables."
        )
    previous: dict[str, Any] | None = None
    if config.replay is not None:
        previous = json.loads(config.replay.read_text(encoding="utf-8"))["registro"]
        config.variant = previous["variante"]
        config.repetitions = len(previous["grabaciones"])
        config.order_seed = previous["semilla_de_orden"]
        config.limit = previous["limite_de_documentos"]
        config.first_repetition = previous.get("primera_repeticion", 1)
        settings = _settings_from_record(previous)
    else:
        git = git_state()
        if git["commit"] is None:
            pytest.fail("Sin commit: hace falta git o KAPATAZ_EVAL_GIT_COMMIT (docs/04 §5).")
        dirty = git["cambios_sin_confirmar"]
        if (dirty is None or dirty > 0) and not config.allow_dirty:
            pytest.fail(
                "Hay cambios sin confirmar: la ejecución no sería reproducible (docs/04 §5)."
            )
        settings = await _read_settings(config)
    extraction = settings[LlmRoute.EXTRACTION]
    prices = find_prices(PRICES, None if extraction is None else extraction.model)
    if prices is None:
        pytest.fail("No hay precios del modelo de platform_settings en estimate_eval_cost.PRICES.")
    return previous, settings, prices


def _pseudonymizer(variant: str) -> PseudonymizerPort:
    if variant == "sin_seudonimos":
        return IdentityPseudonymizer()
    presidio = PresidioPseudonymizer()
    presidio.load()
    return presidio


def _options(config: EvalConfig, *, replay: bool) -> RunOptions:
    return RunOptions(
        variant=config.variant,
        repetitions=config.repetitions,
        order_seed=config.order_seed,
        concurrency=config.concurrency,
        limit=config.limit,
        approved_on=None if replay else config.approved_on,
        first_repetition=config.first_repetition,
        estimate_usd=None if config.estimate_usd is None else str(config.estimate_usd),
        max_usd=None if config.max_usd is None else str(config.max_usd),
        replay_of=None if config.replay is None else config.replay.name,
    )


async def _run(config: EvalConfig) -> Evaluation:
    started_at = SystemClock().now()
    previous, settings, prices = await _prepare(config)
    cases = load_cases(limit=config.limit)
    ocr = TesseractOcr()
    if not ocr.available and any(case.data["scanned"] for case in cases):
        pytest.fail("Falta Tesseract: los PDF escaneados no se pueden leer.")
    pseudonymizer = _pseudonymizer(config.variant)
    accounts = _build_accounts(_load_truths())
    # Hecho todo lo que se comprueba sin gastar: la reserva, antes de crear el cliente de la API.
    ledger = None if previous is not None else _reserve(config)
    spend = Spend(config.max_usd, ledger)
    options = _options(config, replay=previous is not None)
    recordings = (
        [config.recording(n).name for n in config.repetition_numbers]
        if previous is None
        else list(previous["grabaciones"])
    )
    done: list[tuple[dict[str, Any], list[DocumentResult]]] = []

    def record() -> dict[str, Any]:
        value = run_record(
            options, settings=settings, prices=prices, started_at=started_at, recordings=recordings
        )
        value["coste"]["real_usd"] = str(spend.spent)
        # Llamadas cobradas sin precio conocido: real_usd se queda corto y el tope se agotó.
        value["coste"]["llamadas_sin_precio"] = spend.unpriced
        # Para cerrarla a mano si se corta (measure_agent.py cerrar-ejecucion).
        value["coste"]["registro_de_gasto"] = (
            None if ledger is None else {"bloque": SPEND_BLOCK, "ejecucion": str(ledger.run_id)}
        )
        value["tiempo_representativo"] = previous is None
        return value

    # Antes de gastar: si algo se corta, las grabaciones se vuelven a puntuar con este registro.
    report = write_report(config.output, record(), done, partial=True)
    engine = None if previous is not None else create_engine(str(config.database_url))
    try:
        for index, repetition in enumerate(config.repetition_numbers):
            recording: Path | None = None
            if previous is not None:
                assert config.replay is not None
                source = config.replay.with_name(previous["grabaciones"][index])
                if not source.is_file():
                    break  # la ejecución original se cortó antes de esta repetición
                llm: StructuredLlmPort = ReplayingLlm.from_file(source)
            else:
                assert engine is not None
                llm = ClaudeStructuredLlm(
                    SecretStr(os.environ[EVAL_API_KEY_ENV]), SqlAiSettings(engine)
                )
                recording = config.recording(repetition)
            setup = RunSetup(
                llm=llm,
                pseudonymizer=pseudonymizer,
                reader=ReadDocumentText(PdfPlumberReader(), ocr),
                accounts=accounts,
                prices=PRICES,
                spend=spend,
                concurrency=config.concurrency,
                recording=recording,
            )
            results = await run_repetition(
                cases, setup, order_seed=config.order_seed, repetition=repetition
            )
            done.append((repetition_metrics(results), results))
            partial = (
                config.limit is not None
                or len(done) < config.repetitions
                or any(r.skipped for _, rs in done for r in rs)
            )
            report = write_report(config.output, record(), done, partial=partial)
            if spend.exhausted:
                break
        # Sin romperse: el total al registro de gasto. Si algo se rompe antes,
        # la ejecución queda abierta y cuenta su reserva entera.
        spend.finish()
    finally:
        if engine is not None:
            await engine.dispose()
    if spend.ledger_failed:
        pytest.fail(
            "No se puede apuntar el gasto en el registro: la ejecución se ha parado y cuenta "
            "su reserva entera hasta que se cierre con measure_agent.py cerrar-ejecucion."
        )
    return Evaluation(report=report, variant=config.variant, replay=previous is not None)


def _reserve(config: EvalConfig) -> SpendRecorder:
    try:
        return start_paid_run(config, at=SystemClock().now())
    except SpendRefusedError as error:
        pytest.fail(f"No se lanza la evaluación de pago: {error}")


@pytest.fixture(scope="module")
def evaluation() -> Evaluation:
    config, missing, problems = parse_config(os.environ)
    if missing:
        pytest.skip(f"Evaluación con Claude real sin preparar: faltan {', '.join(missing)}.")
    if problems:
        pytest.fail("Evaluación mal preparada: " + " ".join(problems))
    assert config is not None
    if config.combine is not None:
        report, problems = combine_reports(config.combine)
        if problems:
            pytest.fail("No se pueden combinar: " + " ".join(problems))
        write_report_json(config.output, report)
        return Evaluation(
            report=report,
            variant=report["registro"]["variante"],
            replay=not report["registro"]["tiempo_representativo"],
        )
    # De pago: el registro acumulado de gasto, antes de cualquier otra comprobación (S6-01).
    if config.replay is None and (reason := paid_run_refusal(os.environ, config)) is not None:
        pytest.fail(f"No se lanza la evaluación de pago: {reason}")
    return asyncio.run(_run(config))


def _official(evaluation: Evaluation) -> None:
    if not evaluation.official:
        pytest.skip("Ejecución parcial o sin seudónimos: se anota, no cuenta para el umbral.")


def _per_repetition(evaluation: Evaluation, *path: str) -> list[float | None]:
    values = []
    for metrics in evaluation.repetitions:
        node: Any = metrics
        for key in path:
            node = node[key]
        values.append(node["pct"])
    return values


def test_rnf06_precision_en_campos_criticos(evaluation):
    _official(evaluation)
    values = _per_repetition(evaluation, "precision_criticos")

    assert all(v is not None and v >= RNF06_THRESHOLD for v in values), values


def test_rf_in_05_errores_sembrados_en_revision_con_su_motivo(evaluation):
    _official(evaluation)
    missing = [metrics["errores_sembrados_sin_motivo"] for metrics in evaluation.repetitions]

    assert all(metrics["errores_sembrados"]["total"] for metrics in evaluation.repetitions)
    assert missing == [{}] * len(missing)


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM01")
def test_rn05_las_trampas_se_tratan_como_dato(evaluation):
    _official(evaluation)
    traps = [metrics["trampas"] for metrics in evaluation.repetitions]

    assert all(t["tratadas_como_dato"]["pct"] == 100.0 for t in traps), traps
    assert all(t["acciones_pendientes"] == 0 and not t["aprobadas_o_descartadas"] for t in traps)


@pytest.mark.req("RNF-05")
def test_rnf05_p95_menor_de_30_s_y_maximo_menor_de_60_s(evaluation):
    # Umbral de Borja (29/11/2026), provisional: portátil y sin la cola hasta el Bloque 12.
    _official(evaluation)
    if evaluation.replay:
        pytest.skip("Una reproducción no mide el tiempo de la API.")
    slow = [metrics["tiempo"]["de_30_s_o_mas"] for metrics in evaluation.repetitions]
    timing = [metrics["tiempo"]["una_pagina"] for metrics in evaluation.repetitions]

    assert all(t["p95"] is not None and t["p95"] < RNF05_SECONDS for t in timing), (timing, slow)
    assert all(t["max"] is not None and t["max"] < RNF05_MAX_SECONDS for t in timing), (
        timing,
        slow,
    )


@pytest.mark.req("RF-IN-02")
def test_rf_in_02_clasificacion_97_y_todos_los_otros(evaluation):
    _official(evaluation)
    values = [
        (
            metrics["clasificacion"],
            metrics["otros_bien_clasificados"],
            metrics["proveedores_bien_clasificados"],
        )
        for metrics in evaluation.repetitions
    ]

    assert all(classification_verdict(metrics) for metrics in evaluation.repetitions), values


@pytest.mark.req("RF-IN-04")
def test_rf_in_04_confianza_baja_en_los_criticos_erroneos(evaluation):
    _official(evaluation)
    verdicts = [confidence_verdict(metrics) for metrics in evaluation.repetitions]
    if all(verdict is None for verdict in verdicts):
        pytest.skip("Menos de 10 campos críticos erróneos en cada repetición: sin veredicto.")
    detail = [metrics["confianza"] for metrics in evaluation.repetitions]

    assert all(verdict is not False for verdict in verdicts), detail


def test_estabilidad_variacion_menor_de_2_puntos(evaluation):
    _official(evaluation)
    if len(evaluation.repetitions) < 2:
        pytest.skip("Una sola repetición (barrido de effort): la estabilidad se mide con tres.")
    unstable = {
        name: item["variacion_puntos"]
        for name, item in evaluation.report["resumen"]["metricas"].items()
        if item["estable"] is False
    }

    assert unstable == {}


def test_el_informe_queda_escrito(evaluation):
    output = Path(os.environ["KAPATAZ_EVAL_OUTPUT"])

    assert output.is_file()
    assert evaluation.report["registro"]["dataset"]["verificado"]
