"""La evaluación de extracción (Bloque 4) en el registro acumulado de gasto (S6-01, LLM10).

Sin la API de pago (ADR-008): registros en ficheros temporales y, en las
pasadas, ``FakeStructuredLlm`` respondiendo la verdad de referencia. Es el
mismo criterio que ``measure_agent`` (``tests/unit/tools/test_measure_agent.py``):
consultar antes de empezar, reservar antes de la primera llamada, apuntar lo
gastado y fallar cerrado.
"""

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from estimate_eval_cost import ModelPrices, truth_responder
from eval_spend import (
    EVAL_API_KEY_ENV,
    HARD_CAP_USD,
    LEDGER_PATH,
    SpendRecorder,
    SpendRefusedError,
    read_ledger,
)
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from measure_ingestion import REPO_ROOT, _build_accounts, _load_truths
from tests.evals.extraction_eval import (
    BLOCK_BUDGET_USD,
    LEDGER_EXCLUDE,
    PAID_REQUIRED,
    SPEND_BLOCK,
    EvalConfig,
    RunSetup,
    Spend,
    load_cases,
    paid_run_refusal,
    run_repetition,
    start_paid_run,
)

pytestmark = [pytest.mark.infra("candados de la evaluación de pago"), pytest.mark.owasp("LLM10")]

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
OK_ENV = {EVAL_API_KEY_ENV: "clave-de-evaluacion-de-prueba"}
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


def _ledger(tmp_path: Path) -> Path:
    folder = tmp_path / "runs"
    folder.mkdir(exist_ok=True)
    ledger = folder / "gasto-evaluaciones.jsonl"
    ledger.touch()  # como el versionado: sin el fichero no se lanza nada (S6-R-01)
    return ledger


def _config(tmp_path: Path, max_usd: str = "2", *, limit: int | None = None) -> EvalConfig:
    return EvalConfig(
        output=tmp_path / "eval.json",
        approved_on="2026-11-29",
        max_usd=Decimal(max_usd),
        limit=limit,
    )


def _past_run(ledger: Path, block: str, spent: str, *, finished: bool = True) -> None:
    recorder = SpendRecorder(ledger, uuid4())
    recorder.start(block=block, reserved=Decimal(spent) + 1, approved="Borja", pilot=False, at=NOW)
    recorder.document(Decimal(spent))
    if finished:
        recorder.finish(Decimal(spent))


def _lines(ledger: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]


def _pass(case, spend: Spend, prices=FAKE_PRICES):
    setup = RunSetup(
        llm=FakeStructuredLlm(responder=truth_responder(case.data)),
        pseudonymizer=FakePseudonymizer(),
        reader=ReadDocumentText(PdfPlumberReader(), TesseractOcr()),
        accounts=_build_accounts(_load_truths()),
        prices=prices,
        spend=spend,
        concurrency=1,
    )
    return asyncio.run(run_repetition([case], setup, order_seed=1, repetition=1))


def _invoices(count: int):
    cases = [c for c in load_cases() if c.data["document_type"] == "factura"]
    return [c for c in cases if not c.data["scanned"]][:count]


# ------------------------------------------------------------------ antes de empezar


def test_la_clave_es_la_de_evaluacion_y_el_registro_el_comun():
    assert PAID_REQUIRED[0] == EVAL_API_KEY_ENV == "KAPATAZ_EVAL_ANTHROPIC_API_KEY"
    assert "ANTHROPIC_API_KEY" not in PAID_REQUIRED
    assert LEDGER_PATH.parent.name == "runs"
    assert LEDGER_PATH.parent.parent.name == "backend"
    assert SPEND_BLOCK == "bloque-4"
    # Presupuesto aprobado por Borja el 29/11/2026 (docs/04 §4.1, opción A con el +30 %).
    assert Decimal("86.92") == BLOCK_BUDGET_USD


@pytest.mark.parametrize(
    "env",
    [
        {**OK_ENV, "CI": "true"},
        {**OK_ENV, "GITHUB_ACTIONS": "true"},
        {},
        # La clave de la app no vale, ni aunque esté también la de la evaluación.
        {"ANTHROPIC_API_KEY": "clave-de-la-app"},
        {EVAL_API_KEY_ENV: "la-misma", "ANTHROPIC_API_KEY": "la-misma"},
    ],
)
def test_sin_la_clave_de_evaluacion_o_en_ci_no_se_lanza(tmp_path, env):
    assert paid_run_refusal(env, _config(tmp_path), ledger=_ledger(tmp_path)) is not None


def test_con_todo_en_regla_se_puede_lanzar(tmp_path):
    assert paid_run_refusal(OK_ENV, _config(tmp_path), ledger=_ledger(tmp_path)) is None


def test_sin_tope_de_la_ejecucion_no_hay_reserva_y_no_se_lanza(tmp_path):
    config = _config(tmp_path)
    config.max_usd = None

    reason = paid_run_refusal(OK_ENV, config, ledger=_ledger(tmp_path))

    assert reason is not None
    assert "KAPATAZ_EVAL_MAX_USD" in reason


def test_una_sola_ejecucion_no_pasa_del_tope_duro(tmp_path):
    assert (
        paid_run_refusal(OK_ENV, _config(tmp_path, str(HARD_CAP_USD)), ledger=_ledger(tmp_path))
        is None
    )
    reason = paid_run_refusal(OK_ENV, _config(tmp_path, "70.01"), ledger=_ledger(tmp_path))

    assert reason is not None
    assert "tope duro" in reason


def test_el_presupuesto_del_bloque_se_aplica_aunque_quepa_en_el_tope_duro(tmp_path, monkeypatch):
    # Con un presupuesto de bloque menor que el tope duro, manda el del bloque.
    monkeypatch.setattr("tests.evals.extraction_eval.BLOCK_BUDGET_USD", Decimal(10))
    ledger = _ledger(tmp_path)
    _past_run(ledger, SPEND_BLOCK, "8.00")

    reason = paid_run_refusal(OK_ENV, _config(tmp_path, "2.01"), ledger=ledger)

    assert reason is not None
    assert "presupuesto aprobado" in reason
    assert paid_run_refusal(OK_ENV, _config(tmp_path, "2"), ledger=ledger) is None


def test_el_tope_duro_suma_lo_gastado_en_todos_los_bloques(tmp_path):
    ledger = _ledger(tmp_path)
    _past_run(ledger, "bloque-6", "12.00")
    _past_run(ledger, SPEND_BLOCK, "35.50")

    # 47,50 ya gastados: el paso 5 del plan (46 $) cabe en los 86,92 del bloque, no en los 70.
    reason = paid_run_refusal(OK_ENV, _config(tmp_path, "46"), ledger=ledger)

    assert reason is not None
    assert "tope duro" in reason
    assert paid_run_refusal(OK_ENV, _config(tmp_path, "22.50"), ledger=ledger) is None
    assert paid_run_refusal(OK_ENV, _config(tmp_path, "22.51"), ledger=ledger) is not None


def test_una_ejecucion_cortada_del_bloque_6_cuenta_su_reserva_entera(tmp_path):
    ledger = _ledger(tmp_path)
    _past_run(ledger, "bloque-6", "44.00", finished=False)  # reserva 45, sin final

    assert paid_run_refusal(OK_ENV, _config(tmp_path, "25"), ledger=ledger) is None
    assert paid_run_refusal(OK_ENV, _config(tmp_path, "25.01"), ledger=ledger) is not None


@pytest.mark.parametrize(
    "content",
    [
        '{"version":1,"tipo":"inicio"',  # línea a medias
        "no es json\n",
        (
            '{"version":1,"tipo":"documento","ejecucion":"00000000-0000-0000-0000-000000000001",'
            '"gasto_usd":"1.0"}\n'
        ),  # gasto de una ejecución que no empezó
    ],
)
def test_un_registro_que_no_se_puede_leer_no_deja_lanzar_nada(tmp_path, content):
    ledger = _ledger(tmp_path)
    ledger.write_bytes(content.encode())

    reason = paid_run_refusal(OK_ENV, _config(tmp_path), ledger=ledger)

    assert reason is not None
    assert "no se puede leer" in reason


def test_sin_la_carpeta_del_registro_no_se_lanza(tmp_path):
    # En el contenedor, backend/runs sin montar: evaluar.sh no la copia.
    reason = paid_run_refusal(OK_ENV, _config(tmp_path), ledger=tmp_path / "no" / "g.jsonl")

    assert reason is not None
    assert "carpeta" in reason


def test_sin_el_fichero_del_registro_no_se_lanza(tmp_path):
    # S6-R-01: un registro que falta no cuenta 0 gastado, ni se crea al reservar.
    ledger = _ledger(tmp_path)
    ledger.unlink()

    reason = paid_run_refusal(OK_ENV, _config(tmp_path), ledger=ledger)

    assert reason is not None
    assert "historial de git" in reason
    with pytest.raises(SpendRefusedError, match="historial de git"):
        start_paid_run(_config(tmp_path), at=NOW, ledger=ledger)
    assert not ledger.exists()


def test_evaluar_sh_no_copia_el_registro_al_contenedor():
    script = (Path(__file__).parent / "evaluar.sh").read_text(encoding="utf-8")

    assert "--exclude=./runs " in script


def test_el_registro_no_cuenta_como_cambio_sin_confirmar():
    relative = LEDGER_PATH.relative_to(REPO_ROOT).as_posix()

    assert f":(top,exclude){relative}" == LEDGER_EXCLUDE


# ------------------------------------------------------------------ reserva y apuntes


def test_la_reserva_se_apunta_antes_de_la_primera_llamada(tmp_path):
    ledger = _ledger(tmp_path)

    recorder = start_paid_run(_config(tmp_path, "2", limit=5), at=NOW, ledger=ledger)

    [start] = _lines(ledger)
    assert start["tipo"] == "inicio"
    assert start["ejecucion"] == str(recorder.run_id)
    assert start["bloque"] == SPEND_BLOCK
    assert start["reserva_usd"] == "2.000000"
    assert start["aprobado"] == "2026-11-29"
    assert start["piloto"] is True  # la prueba corta
    # Abierta, cuenta la reserva entera.
    assert read_ledger(ledger).block(SPEND_BLOCK) == Decimal(2)
    assert read_ledger(ledger).open_runs == (recorder.run_id,)


def test_si_otra_ejecucion_reservo_antes_esta_no_se_lanza(tmp_path):
    ledger = _ledger(tmp_path)
    _past_run(ledger, "bloque-6", "44.00", finished=False)  # reserva 45

    with pytest.raises(SpendRefusedError, match="Otra ejecución"):
        start_paid_run(_config(tmp_path, "26"), at=NOW, ledger=ledger)
    # La suya queda cerrada sin gasto: no cuenta.
    assert read_ledger(ledger).total == Decimal(45)


def test_sin_poder_escribir_el_registro_no_se_lanza(tmp_path):
    with pytest.raises(SpendRefusedError, match="escribir"):
        start_paid_run(_config(tmp_path), at=NOW, ledger=tmp_path / "no" / "g.jsonl")


def test_cada_documento_y_el_final_quedan_apuntados(tmp_path):
    ledger = _ledger(tmp_path)
    recorder = start_paid_run(_config(tmp_path, "2"), at=NOW, ledger=ledger)
    spend = Spend(Decimal(2), recorder)

    for case in _invoices(2):
        _pass(case, spend)
    spend.finish()

    lines = _lines(ledger)
    assert [line["tipo"] for line in lines] == ["inicio", "documento", "documento", "fin"]
    assert {line["ejecucion"] for line in lines} == {str(recorder.run_id)}
    documented = sum((Decimal(str(line["gasto_usd"])) for line in lines[1:3]), Decimal(0))
    final = Decimal(str(lines[-1]["gasto_usd"]))
    # Sin redondear hacia abajo: lo apuntado nunca es menos que lo gastado.
    assert documented >= spend.spent > 0
    assert final >= spend.spent
    # Terminada, cuenta lo gastado y no la reserva.
    totals = read_ledger(ledger)
    assert totals.block(SPEND_BLOCK) == max(documented, final) < Decimal(2)
    assert totals.open_runs == ()


def test_un_documento_sin_precio_cuenta_la_reserva_aunque_termine(tmp_path):
    ledger = _ledger(tmp_path)
    recorder = start_paid_run(_config(tmp_path, "2"), at=NOW, ledger=ledger)
    spend = Spend(Decimal(2), recorder)

    [result] = _pass(_invoices(1)[0], spend, prices={})  # el modelo que responde no tiene precio
    spend.finish()

    assert result.cost_usd is None
    assert [line["gasto_usd"] for line in _lines(ledger) if line["tipo"] == "documento"] == [None]
    assert spend.exhausted
    assert read_ledger(ledger).block(SPEND_BLOCK) == Decimal(2)


def test_si_no_se_puede_apuntar_no_empieza_ningun_documento_mas(tmp_path):
    ledger = _ledger(tmp_path)
    recorder = start_paid_run(_config(tmp_path, "2"), at=NOW, ledger=ledger)
    spend = Spend(Decimal(2), recorder)
    first, second = _invoices(2)
    ledger.unlink()
    ledger.parent.rmdir()

    [done] = _pass(first, spend)
    [skipped] = _pass(second, spend)
    spend.finish()

    assert done.calls
    assert spend.ledger_failed
    assert spend.exhausted
    assert skipped.skipped == "registro_de_gasto"
    assert not skipped.calls


def test_sin_registro_el_tope_de_la_ejecucion_sigue_igual():
    spend = Spend(Decimal("0.10"))
    spend.document(Decimal("0.10"))
    spend.finish()

    assert spend.exhausted
    assert not spend.ledger_failed
