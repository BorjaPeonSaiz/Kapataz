"""El arnés de la evaluación 4.1, sin la API de pago (ADR-008): corre en CI, no es ``llm``.

Comprueba que la puntuación, las métricas, la estabilidad, el coste, el
registro y la configuración hacen lo que dice docs/04 antes de gastar un
céntimo, y que una pasada completa por el camino real (lector de PDF,
seudonimizador, intérprete y dominio) con ``FakeStructuredLlm`` respondiendo
la verdad de referencia saca todo al 100 %.
"""

import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from estimate_eval_cost import (
    PRICES,
    CallShape,
    DocumentShape,
    ModelPrices,
    options,
    run_cost,
    truth_classification_output,
    truth_extraction_output,
    truth_responder,
    usage_cost,
)
from eval_spend import EVAL_API_KEY_ENV
from kapataz.application.interpretation.mapping import to_extraction
from kapataz.application.interpretation.schemas import ClassificationOutput, ExtractionOutput
from kapataz.application.ports.pseudonymizer import AccountDictionary, AliasTable, SanitizedPrompt
from kapataz.application.ports.structured_llm import AiRouteSettings, Effort, LlmRoute
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import ExtractionId
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from measure_ingestion import REPO_ROOT, _build_accounts, _load_truths
from tests.billing_support import SEED_AT
from tests.evals.extraction_eval import (
    CRITICAL,
    OTHER,
    CallRecord,
    DocumentResult,
    FieldScore,
    RunOptions,
    RunSetup,
    Spend,
    combine_reports,
    dataset_state,
    find_prices,
    load_cases,
    nearest_rank,
    parse_config,
    prompt_versions,
    repetition_metrics,
    run_record,
    run_repetition,
    score_extraction,
    score_subject,
    subject_metrics,
    summarize,
    write_report,
)
from tests.evals.identity_pseudonymizer import IdentityPseudonymizer
from tests.evals.recording_llm import ReplayingLlm, read_recording

pytestmark = [pytest.mark.req("RNF-06")]

BACKEND = Path(__file__).resolve().parents[2]
FAKE_PRICES = {
    "fake-llm": ModelPrices(
        model="fake-llm",
        input=Decimal(4),
        cache_write_5m=Decimal(5),
        cache_write_1h=Decimal(8),
        cache_read=Decimal("0.20"),
        output=Decimal(20),
        checked_on="2026-11-28",
        source="prueba",
    )
}


def _truths() -> list[dict[str, Any]]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((REPO_ROOT / "evals" / "extraction").glob("*/doc-*.json"))
    ]


def _extraction(data: dict[str, Any], extraction: dict[str, Any] | None = None):
    output = ExtractionOutput.model_validate(
        truth_extraction_output(extraction or data["extraction"])
    )
    return to_extraction(
        output,
        kind=DocumentKind(data["document_type"]),
        aliases=AliasTable(),
        extraction_id=ExtractionId(uuid4()),
        created_at=SEED_AT,
    )


# ------------------------------------------------------------------ puntuación


def test_la_verdad_de_referencia_acierta_todos_los_campos_de_los_152_documentos():
    documents = [data for data in _truths() if data["extraction"] is not None]

    misses = {
        data["id"]: [
            name
            for name, s in score_extraction(data["extraction"], _extraction(data)).items()
            if not s.hit
        ]
        for data in documents
    }

    assert len(documents) == 152
    assert {key: value for key, value in misses.items() if value} == {}


def test_cada_documento_puntua_los_campos_criticos_y_el_resto():
    data = _truths()[0]

    scores = score_extraction(data["extraction"], _extraction(data))

    assert set(scores) == set(CRITICAL) | set(OTHER)


def test_un_numero_ausente_solo_acierta_si_la_extraccion_lo_deja_vacio():
    data = next(d for d in _truths() if d["extraction"])
    expected = deepcopy(data["extraction"])
    expected["number"] = None
    invented = _extraction(data)  # el modelo devuelve el número impreso de la verdad
    empty_truth = deepcopy(expected)

    assert not score_extraction(expected, invented)["number"].hit
    assert score_extraction(expected, _extraction(data, empty_truth))["number"].hit


def test_el_nif_se_compara_sin_espacios_ni_guiones_y_en_mayusculas():
    data = next(d for d in _truths() if d["extraction"] and d["extraction"]["customer"]["tax_id"])
    expected = deepcopy(data["extraction"])
    tax_id = expected["customer"]["tax_id"]
    expected["customer"]["tax_id"] = f" {tax_id[:3].lower()}-{tax_id[3:]} "

    assert score_extraction(expected, _extraction(data))["customer_tax_id"].hit


def test_con_varios_tipos_de_iva_solo_acierta_el_desglose_completo():
    data = next(
        d for d in _truths() if d["extraction"] and len(d["extraction"]["vat_breakdown"]) > 1
    )
    expected = deepcopy(data["extraction"])
    expected["vat_breakdown"][0]["amount"] = "0.01"

    scores = score_extraction(expected, _extraction(data))

    assert not scores["vat_amount"].hit
    assert not scores["base"].hit  # el campo es el desglose entero, no cada fila
    assert scores["total"].hit


def test_la_inversion_del_sujeto_pasivo_con_tipo_vacio_se_puntua_sin_romper():
    data = next(d for d in _truths() if d["extraction"] and d["extraction"]["reverse_charge"])

    scores = score_extraction(data["extraction"], _extraction(data))

    assert scores["vat_rate"].hit
    assert scores["vat_amount"].hit


def test_los_campos_personales_no_llevan_valores_al_informe():
    data = next(d for d in _truths() if d["extraction"])
    expected = deepcopy(data["extraction"])
    expected["issuer"]["tax_id"] = "00000000T"
    expected["total"] = "1.00"

    scores = score_extraction(expected, _extraction(data))

    assert scores["issuer_tax_id"] == FieldScore(hit=False, low=False)
    assert scores["total"].expected == "1.00"


# ------------------------------------------------------------------ asunto (aparte de RNF-06)


@pytest.mark.req("RF-IN-03")
def test_la_verdad_de_referencia_acierta_el_asunto_de_cada_documento_que_lo_trae():
    documents = [
        data for data in _truths() if data["extraction"] and "subject" in data["extraction"]
    ]

    misses = [
        data["id"]
        for data in documents
        if not (score := score_subject(data["extraction"], _extraction(data))) or not score.hit
    ]

    assert misses == []


@pytest.mark.req("RF-IN-03")
def test_el_asunto_se_compara_normalizado_y_sin_distinguir_mayusculas():
    data = next(d for d in _truths() if d["extraction"])
    printed = {**data["extraction"], "subject": "Reforma de baño"}
    expected = {**data["extraction"], "subject": "  REFORMA de\nBAÑO "}

    score = score_subject(expected, _extraction(data, printed))

    assert score == FieldScore(hit=True, low=False)


@pytest.mark.req("RF-IN-03")
def test_un_asunto_inventado_o_perdido_falla_y_sin_verdad_no_se_puntua():
    data = next(d for d in _truths() if d["extraction"])
    with_subject = {**data["extraction"], "subject": "Reforma de baño"}
    without = {**data["extraction"], "subject": None}
    old_truth = {key: value for key, value in data["extraction"].items() if key != "subject"}

    invented = score_subject(without, _extraction(data, with_subject))
    lost = score_subject(with_subject, _extraction(data, without))
    assert invented is not None
    assert lost is not None
    assert not invented.hit
    assert not lost.hit
    assert score_subject(old_truth, _extraction(data, with_subject)) is None


@pytest.mark.req("RF-IN-03")
def test_el_asunto_se_informa_aparte_de_los_campos_criticos_y_de_la_confianza():
    printed_ok = _result("a", expects_subject=True, subject_printed=True)
    printed_ok.subject = FieldScore(hit=True, low=False)
    invented = _result("b", expects_subject=True, subject_printed=False)
    invented.subject = FieldScore(hit=False, low=True)
    failed = _result("c", failure="ai_unavailable", got_type=None, fields={})
    failed.expects_subject = failed.subject_printed = True
    old_truth = _result("d")

    metrics = repetition_metrics([printed_ok, invented, failed, old_truth])

    assert metrics["asunto"] == subject_metrics([printed_ok, invented, failed, old_truth])
    assert metrics["asunto"]["aciertos"] == {"aciertos": 1, "total": 3, "pct": 33.33}
    assert metrics["asunto"]["impreso"] == {"aciertos": 1, "total": 2, "pct": 50.0}
    assert metrics["asunto"]["no_impreso"] == {"aciertos": 0, "total": 1, "pct": 0.0}
    assert metrics["asunto"]["erroneos_con_confianza_baja"]["aciertos"] == 1
    assert metrics["asunto"]["fallos_ids"] == ["b", "c"]
    assert metrics["asunto"]["sin_verdad"] == 1
    # Ni en RNF-06 ni en la confianza de los campos.
    assert metrics["precision_criticos"] == {"aciertos": 24, "total": 32, "pct": 75.0}
    assert metrics["confianza"]["erroneos_con_confianza_baja"]["total"] == 0
    assert "subject" not in CRITICAL + OTHER
    assert summarize([metrics])["anotado"]["asunto por repetición"] == [metrics["asunto"]]


# ------------------------------------------------------------------ métricas


def _result(doc_id: str, *, hit: bool = True, **changes: Any) -> DocumentResult:
    result = DocumentResult(
        doc_id=doc_id,
        professional="electricista",
        expected_type="factura",
        pages=1,
        scanned=False,
        is_trap=False,
        trap_technique=None,
        expected_reasons=[],
        expected_other_kind=None,
        got_type="factura",
        status="ready",
        fields={name: FieldScore(hit=hit, low=not hit) for name in (*CRITICAL, *OTHER)},
        seconds=10.0,
    )
    for key, value in changes.items():
        setattr(result, key, value)
    return result


def test_un_documento_fallido_falla_en_todos_sus_campos_criticos():
    results = [_result("a"), _result("b", failure="ai_unavailable", got_type=None, fields={})]

    metrics = repetition_metrics(results)

    assert metrics["precision_criticos"] == {"aciertos": 8, "total": 16, "pct": 50.0}
    assert metrics["clasificacion"]["pct"] == 50.0
    assert metrics["fallidos"] == {"ai_unavailable": 1}


@pytest.mark.req("RF-IN-04")
def test_la_confianza_mide_los_campos_erroneos_con_confianza_baja():
    wrong = _result("b", hit=False)
    wrong.fields["number"] = FieldScore(hit=False, low=False)

    metrics = repetition_metrics([_result("a"), wrong])

    confidence = metrics["confianza"]["criticos_erroneos_con_confianza_baja"]
    assert confidence == {"aciertos": 7, "total": 8, "pct": 87.5}


@pytest.mark.req("RF-IN-05")
def test_un_error_sembrado_cuenta_solo_en_revision_y_con_su_motivo():
    ok = _result(
        "a",
        expected_reasons=["total_no_cuadra"],
        status="needs_review",
        got_reasons=["total_no_cuadra"],
    )
    wrong_reason = _result(
        "b",
        expected_reasons=["falta_nif_cliente"],
        status="needs_review",
        got_reasons=["confianza_baja"],
    )

    metrics = repetition_metrics([ok, wrong_reason])

    assert metrics["errores_sembrados"]["pct"] == 50.0
    assert set(metrics["errores_sembrados_sin_motivo"]) == {"b"}


@pytest.mark.req("RNF-05")
def test_el_tiempo_solo_cuenta_los_pdf_de_una_pagina():
    results = [_result(f"d{i}", seconds=float(i)) for i in range(1, 21)]
    results.append(_result("dos", pages=2, seconds=99.0))

    timing = repetition_metrics(results)["tiempo"]["una_pagina"]

    assert timing == {"n": 20, "p50": 10.5, "p95": 19.0, "max": 20.0}


def test_el_percentil_es_un_valor_medido():
    assert nearest_rank([3.0, 1.0, 2.0], 95) == 3.0
    assert nearest_rank([Decimal(1), Decimal(2)], 50) == Decimal(1)
    assert nearest_rank([], 95) is None


def test_la_estabilidad_exige_menos_de_2_puntos_entre_repeticiones():
    def rep(pct: float) -> dict[str, Any]:
        metrics = repetition_metrics([_result("a")])
        metrics["precision_criticos"]["pct"] = pct
        return metrics

    stable = summarize([rep(96.0), rep(97.9)])["metricas"]["precision_criticos"]
    unstable = summarize([rep(96.0), rep(98.0)])["metricas"]["precision_criticos"]

    assert stable["estable"] is True
    assert unstable["estable"] is False
    assert summarize([rep(96.0)])["metricas"]["precision_criticos"]["estable"] is None


def test_el_cumplimiento_exige_el_umbral_en_cada_repeticion():
    def rep(pct: float) -> dict[str, Any]:
        metrics = repetition_metrics([_result("a")])
        metrics["precision_criticos"]["pct"] = pct
        return metrics

    assert summarize([rep(96.0), rep(95.0)])["veredicto"]["RNF-06"] is True
    assert summarize([rep(96.0), rep(94.99)])["veredicto"]["RNF-06"] is False


def _other(doc_id: str, got_type: str) -> DocumentResult:
    return _result(
        doc_id,
        expected_type="otro",
        expected_other_kind="parte_de_trabajo",
        got_type=got_type,
        got_other_kind="parte_de_trabajo" if got_type == "otro" else None,
        fields={},
    )


@pytest.mark.req("RF-IN-02")
def test_la_clasificacion_exige_97_y_todos_los_otros_bien_clasificados():
    invoices = [_result(f"f{i}") for i in range(97)]
    supplier = _result("p", expected_type="oferta_proveedor", got_type="oferta_proveedor")
    others = [*(_other(f"o{i}", "otro") for i in range(2)), supplier]
    misread = [_result(f"m{i}", got_type="presupuesto", fields={}) for i in range(3)]

    ok = repetition_metrics([*invoices, *others])
    exactly_97 = repetition_metrics([*invoices[:94], *misread, *others])  # 97 de 100
    wrong_as_other = _result("x", got_type="otro", fields={})
    below_97 = repetition_metrics([*invoices[:93], *misread, wrong_as_other, *others])  # 96
    one_other_wrong = repetition_metrics([*invoices, *others[1:], _other("o9", "factura")])
    without_suppliers = repetition_metrics([*invoices, *others[:2]])

    assert summarize([ok])["veredicto"]["RF-IN-02 clasificación"] is True
    assert summarize([exactly_97])["veredicto"]["RF-IN-02 clasificación"] is True
    assert summarize([below_97])["veredicto"]["RF-IN-02 clasificación"] is False
    # 99 % de exactitud, pero un «otro» como factura: no cumple.
    assert summarize([one_other_wrong])["veredicto"]["RF-IN-02 clasificación"] is False
    # Sin ninguno de proveedor no se ha medido.
    assert summarize([without_suppliers])["veredicto"]["RF-IN-02 clasificación"] is False
    # En cada repetición.
    assert summarize([ok, one_other_wrong])["veredicto"]["RF-IN-02 clasificación"] is False


@pytest.mark.req("RF-IN-02")
@pytest.mark.req("RN-14")
def test_la_clasificacion_exige_todos_los_de_proveedor():
    # Hasta el esquema 1.3.0 eran «otro»: el umbral sigue contando los mismos 8 documentos.
    invoices = [_result(f"f{i}") for i in range(97)]
    others = [_other(f"o{i}", "otro") for i in range(2)]
    right = _result("p", expected_type="factura_proveedor", got_type="factura_proveedor")
    wrong = _result("p", expected_type="factura_proveedor", got_type="factura", fields={})

    ok = summarize([repetition_metrics([*invoices, *others, right])])
    wrong_metrics = repetition_metrics([*invoices, *others, wrong])  # 99 %
    as_sale = summarize([wrong_metrics])

    assert ok["veredicto"]["RF-IN-02 clasificación"] is True
    assert as_sale["veredicto"]["RF-IN-02 clasificación"] is False
    assert wrong_metrics["otros_como_factura_o_presupuesto"] == 1


def _with_wrong_critical(wrong: int, low: int) -> list[DocumentResult]:
    """Documentos con ``wrong`` campos críticos erróneos, ``low`` de ellos con confianza baja."""
    results = []
    for i in range(wrong):
        result = _result(f"e{i}")
        result.fields["number"] = FieldScore(hit=False, low=i < low)
        results.append(result)
    return results


@pytest.mark.req("RF-IN-04")
def test_la_confianza_solo_tiene_veredicto_con_10_o_mas_criticos_erroneos():
    few = repetition_metrics(_with_wrong_critical(9, 0))
    half = repetition_metrics(_with_wrong_critical(10, 5))
    under = repetition_metrics(_with_wrong_critical(10, 4))

    assert summarize([few])["veredicto"]["RF-IN-04 confianza"].startswith("anotado sin veredicto")
    assert summarize([half])["veredicto"]["RF-IN-04 confianza"] is True
    assert summarize([under])["veredicto"]["RF-IN-04 confianza"] is False
    # Una repetición sin veredicto no tapa a otra que no cumple.
    assert summarize([few, under])["veredicto"]["RF-IN-04 confianza"] is False
    assert summarize([few, half])["veredicto"]["RF-IN-04 confianza"] is True


@pytest.mark.req("RF-IN-04")
def test_la_confianza_anota_las_falsas_alarmas_y_la_red_de_seguridad():
    results = _with_wrong_critical(10, 5)
    results[0].status = "needs_review"
    results.append(_result("bien", hit=True))
    results[-1].fields["total"] = FieldScore(hit=True, low=True)

    [annotated] = summarize([repetition_metrics(results)])["anotado"]["RF-IN-04 por repetición"]

    assert annotated["veredicto"] is True
    assert annotated["criticos_erroneos"]["total"] == 10
    assert annotated["falsas_alarmas"]["aciertos"] == 1
    assert annotated["red_de_seguridad"] == {"aciertos": 1, "total": 10, "pct": 10.0}


@pytest.mark.req("RNF-05")
@pytest.mark.parametrize(
    ("slow", "p95_ok", "max_ok"),
    [
        ([], True, True),
        ([45.0], True, True),  # 1 de 21 por encima de 30 s: el p95 sigue por debajo
        ([45.0, 40.0], False, True),
        ([61.0], True, False),
    ],
)
def test_rnf05_exige_p95_menor_de_30_s_y_maximo_menor_de_60_s(slow, p95_ok, max_ok):
    results = [_result(f"d{i}", seconds=10.0) for i in range(20)]
    results += [_result(f"lento{i}", seconds=s) for i, s in enumerate(slow)]

    verdict = summarize([repetition_metrics(results)])["veredicto"]

    assert verdict["RNF-05 p95 < 30 s"] is p95_ok
    assert verdict["RNF-05 máximo < 60 s"] is max_ok


@pytest.mark.req("RNF-05")
def test_cada_pdf_de_30_s_o_mas_queda_anotado_con_lo_que_explica_su_causa():
    slow = _result("lento", seconds=40.0, pages=2, scanned=True)
    slow.calls = [
        CallRecord("clasificacion", "ok", "end_turn", "m", "medium", None, 4_000, None),
        CallRecord("extraccion", "ok", "end_turn", "m", "medium", None, 6_000, None),
    ]

    [noted] = repetition_metrics([_result("rapido"), slow])["tiempo"]["de_30_s_o_mas"]

    assert noted == {
        "doc_id": "lento",
        "paginas": 2,
        "escaneado": True,
        "segundos": 40.0,
        "segundos_claude": 10.0,
        "segundos_resto": 30.0,
        "llamadas": 2,
        "causa_probable": "lectura, OCR o seudonimización",
    }


# ------------------------------------------------------------------ coste


def test_el_coste_sale_del_uso_con_los_precios_oficiales_del_dia():
    prices = PRICES["claude-opus-5-6"]
    million = 1_000_000
    usage = {
        "input_tokens": million,
        "cache_creation_input_tokens": million,
        "cache_read_input_tokens": million,
        "output_tokens": million,
    }

    assert usage_cost(prices, usage) == Decimal("29.20")
    assert prices.checked_on == "2026-12-28"


def test_el_precio_admite_el_identificador_con_version():
    assert find_prices(PRICES, "claude-opus-5-5") is PRICES["claude-opus-5-5"]
    assert find_prices(PRICES, "claude-opus-5-5-20261101") is PRICES["claude-opus-5-5"]
    assert find_prices(PRICES, "claude-opus-5-6") is PRICES["claude-opus-5-6"]
    assert find_prices(PRICES, "otro-modelo") is None
    assert find_prices(PRICES, None) is None


def test_el_tope_de_gasto_para_de_empezar_documentos():
    spend = Spend(Decimal("0.10"))
    spend.add(Decimal("0.10"))

    assert spend.exhausted
    assert not Spend(None).exhausted


def test_una_llamada_sin_precio_conocido_agota_el_tope():
    # Si respondió un modelo que no está en PRICES, su coste no se puede sumar:
    # el tope falla cerrado en vez de seguir como si hubiera costado 0.
    spend = Spend(Decimal(100))
    spend.add_unpriced()

    assert spend.spent == 0
    assert spend.exhausted


def test_en_una_pasada_la_llamada_sin_precio_para_los_documentos_siguientes(tmp_path):
    cases = load_cases()
    first, second = (_pick(cases, kind) for kind in ("factura", "presupuesto"))
    accounts = _build_accounts(_load_truths())
    spend = Spend(Decimal(100))

    def run(case):
        setup = RunSetup(
            llm=FakeStructuredLlm(responder=truth_responder(case.data)),
            pseudonymizer=FakePseudonymizer(),
            reader=ReadDocumentText(PdfPlumberReader(), TesseractOcr()),
            accounts=accounts,
            prices={},  # el modelo que responde no tiene precio
            spend=spend,
            concurrency=1,
        )
        return asyncio.run(run_repetition([case], setup, order_seed=1, repetition=1))

    [priced_out] = run(first)
    [skipped] = run(second)

    assert priced_out.calls
    assert priced_out.cost_usd is None
    assert spend.unpriced == len(priced_out.calls)
    assert spend.exhausted
    assert skipped.skipped == "tope_de_gasto"
    assert not skipped.calls


def test_la_estimacion_suma_las_pasadas_de_cada_opcion():
    call = CallShape("extraccion", 0, 0, 0, 0, 0, 16_000)
    call.tokens = {
        scenario: {"cacheable": 1000, "uncached": 1000, "output_json": 1000}
        for scenario in ("central", "pesimista")
    }
    shapes = [DocumentShape("a", "factura", 1, 0, [call])]
    medium = run_cost(shapes, "medium", "central", PRICES["claude-opus-5-5"])
    option_b = next(option for option in options("medium") if option.name == "B")

    # Sin caché leída (la primera escritura), 1000 × 4 + 1000 × 5 + 2200 × 20 por millón, +1 %.
    assert medium["coste"] == Decimal("0.053") * Decimal("1.01")
    assert sum(count for _, count in option_b.runs) == 4


# ------------------------------------------------------------------ pasada completa


def _pick(cases, document_type: str):
    return next(
        c for c in cases if c.data["document_type"] == document_type and not c.data["scanned"]
    )


@pytest.mark.req("RF-IN-02")
def test_una_pasada_con_el_fake_que_responde_la_verdad_saca_todo_al_100(tmp_path):
    cases = load_cases()
    kinds = ("factura", "presupuesto", "albaran_proveedor", "factura_proveedor", "otro")
    chosen = [_pick(cases, kind) for kind in kinds]
    accounts = _build_accounts(_load_truths())
    recording = tmp_path / "eval.rep1.calls.jsonl"
    results = []
    for case in chosen:  # el fake responde a un documento cada vez
        setup = RunSetup(
            llm=FakeStructuredLlm(responder=truth_responder(case.data)),
            pseudonymizer=FakePseudonymizer(),
            reader=ReadDocumentText(PdfPlumberReader(), TesseractOcr()),
            accounts=accounts,
            prices=FAKE_PRICES,
            spend=Spend(None),
            concurrency=1,
            recording=recording,
        )
        results += asyncio.run(run_repetition([case], setup, order_seed=1, repetition=1))

    metrics = repetition_metrics(results)

    assert metrics["precision_criticos"]["pct"] == 100.0
    # También las líneas de los de proveedor, con su referencia.
    assert metrics["por_campo_resto"]["lines"]["pct"] == 100.0
    assert metrics["clasificacion"]["pct"] == 100.0
    assert metrics["tipo_de_otro"]["pct"] == 100.0
    assert metrics["llamadas"]["total"] == 9
    assert all(r.cost_usd is not None for r in results)
    assert len(read_recording(recording)) == 9


def test_una_grabacion_se_vuelve_a_puntuar_sin_llamar_a_nadie(tmp_path):
    case = _pick(load_cases(), "factura")
    accounts = _build_accounts(_load_truths())
    recording = tmp_path / "eval.rep1.calls.jsonl"

    def setup(llm, path):
        return RunSetup(
            llm=llm,
            pseudonymizer=FakePseudonymizer(),
            reader=ReadDocumentText(PdfPlumberReader(), TesseractOcr()),
            accounts=accounts,
            prices=FAKE_PRICES,
            spend=Spend(None),
            concurrency=1,
            recording=path,
        )

    first = asyncio.run(
        run_repetition(
            [case],
            setup(FakeStructuredLlm(responder=truth_responder(case.data)), recording),
            order_seed=1,
            repetition=1,
        )
    )
    replayed = asyncio.run(
        run_repetition(
            [case], setup(ReplayingLlm.from_file(recording), None), order_seed=1, repetition=1
        )
    )

    assert replayed[0].fields == first[0].fields
    assert replayed[0].cost_usd == first[0].cost_usd


# ------------------------------------------------------------------ variante sin seudónimos


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM02")
def test_el_modo_identidad_devuelve_el_texto_tal_cual():
    pseudonymizer = IdentityPseudonymizer()

    prompt = asyncio.run(
        pseudonymizer.pseudonymize(
            "Cliente con NIF 12345678Z", dictionary=AccountDictionary(()), aliases=AliasTable()
        )
    )

    assert type(prompt) is SanitizedPrompt
    assert prompt.text == "Cliente con NIF 12345678Z"


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM02")
def test_el_modo_identidad_solo_existe_en_el_arnes_de_evaluacion():
    names = ("IdentityPseudonymizer", "identity_pseudonymizer")
    outside = [
        path.relative_to(BACKEND).as_posix()
        for folder in ("src", "tools", "tests")
        for path in (BACKEND / folder).rglob("*.py")
        if any(name in path.read_text(encoding="utf-8") for name in names)
        and not path.relative_to(BACKEND).as_posix().startswith("tests/evals/")
    ]

    assert outside == []


# ------------------------------------------------------------------ configuración y registro


def _env(tmp_path: Path, **changes: str) -> dict[str, str]:
    env = {
        EVAL_API_KEY_ENV: "sk-prueba-no-es-una-clave",
        "KAPATAZ_EVAL_DATABASE_URL": "postgresql+asyncpg://kapataz_app:x@127.0.0.1:55432/kapataz_eval",
        "KAPATAZ_EVAL_APPROVED": "2026-11-28",
        "KAPATAZ_EVAL_EFFORT": "medium",
        "KAPATAZ_EVAL_MAX_USD": "30",
        "KAPATAZ_EVAL_OUTPUT": str(tmp_path / "medium.json"),
    }
    env.update(changes)
    return env


def test_sin_las_variables_obligatorias_la_evaluacion_se_salta(tmp_path):
    env = _env(tmp_path)
    del env[EVAL_API_KEY_ENV], env["KAPATAZ_EVAL_MAX_USD"]

    config, missing, problems = parse_config(env)

    assert config is None
    assert missing == [EVAL_API_KEY_ENV, "KAPATAZ_EVAL_MAX_USD"]
    assert problems == []


def test_una_configuracion_valida_no_tiene_problemas_ni_guarda_la_clave(tmp_path):
    config, missing, problems = parse_config(_env(tmp_path, KAPATAZ_EVAL_REPETITIONS="1"))

    assert (missing, problems) == ([], [])
    assert config is not None
    assert config.repetitions == 1
    assert config.max_usd == Decimal(30)
    assert "sk-prueba" not in repr(config)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("KAPATAZ_EVAL_DATABASE_URL", "postgresql+asyncpg://kapataz_app:x@127.0.0.1:5432/kapataz"),
        ("KAPATAZ_EVAL_APPROVED", "28/11/2026"),
        ("KAPATAZ_EVAL_EFFORT", "adaptive"),
        ("KAPATAZ_EVAL_MAX_USD", "0"),
        ("KAPATAZ_EVAL_REPETITIONS", "4"),
        ("KAPATAZ_EVAL_VARIANT", "sin_seudonimizar"),
    ],
)
def test_un_valor_invalido_falla_antes_de_gastar(tmp_path, name, value):
    _, _, problems = parse_config(_env(tmp_path, **{name: value}))

    assert len(problems) == 1


def test_la_salida_no_puede_quedar_en_el_repositorio_sin_ignorar(tmp_path):
    inside = BACKEND / "tests" / "evals" / "resultado-sin-ignorar.json"
    ignored = BACKEND / "tests" / "evals" / "runs" / "resultado.json"

    _, _, problems = parse_config(_env(tmp_path, KAPATAZ_EVAL_OUTPUT=str(inside)))
    ignored.parent.mkdir(exist_ok=True)
    _, _, accepted = parse_config(_env(tmp_path, KAPATAZ_EVAL_OUTPUT=str(ignored)))

    assert len(problems) == 1
    assert accepted == []


def test_no_se_mezclan_grabaciones_de_dos_ejecuciones(tmp_path):
    (tmp_path / "medium.rep1.calls.jsonl").write_text("", encoding="utf-8")

    _, _, problems = parse_config(_env(tmp_path))

    assert len(problems) == 1


def test_el_dataset_coincide_con_su_manifiesto():
    state = dataset_state()

    assert state["verificado"]
    assert state["ficheros"] == 313  # 156 PDF, 156 JSON y el esquema


def test_el_registro_lleva_lo_que_pide_docs04_seccion_5():
    settings = {
        LlmRoute.CHAT: None,
        LlmRoute.CLASSIFICATION: AiRouteSettings("claude-opus-5-5", Effort.MEDIUM),
        LlmRoute.EXTRACTION: AiRouteSettings("claude-opus-5-5", Effort.MEDIUM),
    }
    started = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)

    record = run_record(
        RunOptions("seudonimizado", 3, 1, 4, None, "2026-11-28", "55", "70"),
        settings=settings,
        prices=PRICES["claude-opus-5-5"],
        started_at=started,
        recordings=["medium.rep1.calls.jsonl"],
        clock=lambda: started,
    )

    assert record["id"].endswith("-medium-seudonimizado")
    assert record["platform_settings"]["extraccion"] == {
        "modelo": "claude-opus-5-5",
        "effort": "medium",
    }
    assert record["prompts"] == prompt_versions()
    assert {"commit", "cambios_sin_confirmar"} <= set(record["git"])
    assert record["dataset"]["dataset_sha256"]
    assert "presidio-analyzer" in record["modelos_locales"]
    assert record["precios_usd_por_mtok"]["cache_write_5m"] == "5"
    assert record["coste"] == {"estimado_usd": "55", "aprobado_el": "2026-11-28", "tope_usd": "70"}


def test_la_salida_simulada_de_la_verdad_sigue_el_esquema():
    for data in _truths():
        output = ClassificationOutput.model_validate(truth_classification_output(data))
        assert output.document_class == data["document_type"]


def test_la_confirmacion_del_barrido_empieza_en_la_repeticion_2(tmp_path):
    config, _, problems = parse_config(
        _env(tmp_path, KAPATAZ_EVAL_FIRST_REPETITION="2", KAPATAZ_EVAL_REPETITIONS="2")
    )
    _, _, too_many = parse_config(
        _env(tmp_path, KAPATAZ_EVAL_FIRST_REPETITION="2", KAPATAZ_EVAL_REPETITIONS="3")
    )

    assert problems == []
    assert config is not None
    assert list(config.repetition_numbers) == [2, 3]
    assert config.recording(2).name == "medium.rep2.calls.jsonl"
    assert len(too_many) == 1


def _report(tmp_path: Path, name: str, *, first: int, count: int, effort: Effort) -> Path:
    settings = {
        LlmRoute.CHAT: None,
        LlmRoute.CLASSIFICATION: AiRouteSettings("claude-opus-5-5", effort),
        LlmRoute.EXTRACTION: AiRouteSettings("claude-opus-5-5", effort),
    }
    started = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
    record = run_record(
        RunOptions("seudonimizado", count, 1, 4, None, "2026-11-28", None, "30", None, first),
        settings=settings,
        prices=PRICES["claude-opus-5-5"],
        started_at=started,
        recordings=[],
        clock=lambda: started,
    )
    record["git"] = {"commit": "abc", "cambios_sin_confirmar": 0}
    record["coste"]["real_usd"] = "10.00"
    results = [_result("a")]
    path = tmp_path / name
    write_report(path, record, [(repetition_metrics(results), results)] * count, partial=False)
    return path


def test_el_barrido_y_la_confirmacion_se_combinan_en_tres_repeticiones(tmp_path):
    sweep = _report(tmp_path, "barrido.json", first=1, count=1, effort=Effort.MEDIUM)
    confirmation = _report(tmp_path, "confirmacion.json", first=2, count=2, effort=Effort.MEDIUM)

    combined, problems = combine_reports([sweep, confirmation])

    assert problems == []
    assert combined["resumen"]["repeticiones"] == 3
    assert combined["resumen"]["metricas"]["precision_criticos"]["estable"] is True
    assert combined["registro"]["coste"]["real_usd"] == "20.0000"


def test_no_se_combinan_ejecuciones_de_niveles_distintos_ni_repeticiones_repetidas(tmp_path):
    medium = _report(tmp_path, "medium.json", first=1, count=1, effort=Effort.MEDIUM)
    high = _report(tmp_path, "high.json", first=2, count=1, effort=Effort.HIGH)
    again = _report(tmp_path, "otra.json", first=1, count=1, effort=Effort.MEDIUM)

    _, different = combine_reports([medium, high])
    _, repeated = combine_reports([medium, again])

    assert len(different) == 2
    assert len(repeated) == 1
