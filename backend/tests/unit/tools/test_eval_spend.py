"""El registro acumulado del gasto de las evaluaciones de pago (S6-01, LLM10).

Solo ficheros temporales: nada aquí llama a la API ni gasta nada.
"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from eval_spend import EMPTY, LedgerError, SpendRecorder, amount_text, read_ledger

pytestmark = [pytest.mark.infra("candados de la evaluación de pago"), pytest.mark.owasp("LLM10")]

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def _started(tmp_path, *, reserved: str = "5", block: str = "bloque-6") -> SpendRecorder:
    recorder = SpendRecorder(tmp_path / "gasto.jsonl", uuid4())
    recorder.start(block=block, reserved=Decimal(reserved), approved="Borja", pilot=True, at=NOW)
    return recorder


def test_sin_registro_no_hay_nada_gastado(tmp_path):
    assert read_ledger(tmp_path / "no-existe.jsonl") == EMPTY


def test_los_importes_se_apuntan_en_texto_redondeando_hacia_arriba():
    assert amount_text(Decimal("0.0000001")) == "0.000001"
    assert amount_text(Decimal("1.2345671")) == "1.234568"
    assert amount_text(Decimal(3)) == "3.000000"
    with pytest.raises(ValueError, match="negativo"):
        amount_text(Decimal(-1))


def test_terminada_cuenta_lo_gastado_y_abierta_su_reserva(tmp_path):
    finished = _started(tmp_path)
    finished.conversation(Decimal("0.25"))
    finished.finish(Decimal("0.25"))
    cut = _started(tmp_path, reserved="2", block="bloque-4")
    cut.conversation(Decimal("0.5"))

    totals = read_ledger(tmp_path / "gasto.jsonl")

    assert totals.block("bloque-6") == Decimal("0.25")
    assert totals.block("bloque-4") == Decimal(2)
    assert totals.total == Decimal("2.25")
    assert totals.open_runs == (cut.run_id,)


def test_una_conversacion_sin_precio_cuenta_la_reserva_aunque_termine(tmp_path):
    recorder = _started(tmp_path, reserved="5")
    recorder.conversation(Decimal("0.1"))
    recorder.conversation(None)
    recorder.finish(Decimal("0.1"))

    assert read_ledger(tmp_path / "gasto.jsonl").total == Decimal(5)


def test_el_cierre_a_mano_cuenta_lo_de_la_consola_o_lo_apuntado_si_es_mas(tmp_path):
    recorder = _started(tmp_path, reserved="5")
    recorder.conversation(Decimal("1.5"))
    recorder.close(Decimal("1.75"), approved="Borja", at=NOW)
    assert read_ledger(tmp_path / "gasto.jsonl").total == Decimal("1.75")

    other = _started(tmp_path, reserved="5")
    other.conversation(Decimal(2))
    other.close(Decimal(1), approved="Borja", at=NOW)
    totals = read_ledger(tmp_path / "gasto.jsonl")
    assert totals.total == Decimal("3.75")
    assert totals.open_runs == ()


@pytest.mark.parametrize(
    "tail",
    [
        "conversacion_despues_del_fin",
        "inicio_repetido",
        "fin_repetido",
        "tipo_desconocido",
        "importe_negativo",
    ],
)
def test_lo_que_no_cuadra_hace_ilegible_el_registro(tmp_path, tail):
    recorder = _started(tmp_path)
    path = tmp_path / "gasto.jsonl"
    match tail:
        case "conversacion_despues_del_fin":
            recorder.finish(Decimal(0))
            recorder.conversation(Decimal(1))
        case "inicio_repetido":
            recorder.start(block="bloque-6", reserved=Decimal(1), approved="x", pilot=False, at=NOW)
        case "fin_repetido":
            recorder.finish(Decimal(0))
            recorder.finish(Decimal(0))
        case "tipo_desconocido":
            with path.open("a", encoding="utf-8") as ledger:
                ledger.write(f'{{"version":1,"tipo":"borrar","ejecucion":"{recorder.run_id}"}}\n')
        case "importe_negativo":
            with path.open("a", encoding="utf-8") as ledger:
                ledger.write(
                    f'{{"version":1,"tipo":"conversacion","ejecucion":"{recorder.run_id}",'
                    '"gasto_usd":"-1"}\n'
                )

    with pytest.raises(LedgerError, match="línea"):
        read_ledger(path)
