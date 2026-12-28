"""Tokens, límite mensual y periodo del uso de IA (ADR-028, RF-UC-01)."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from kapataz.domain.ai_usage.model import (
    InvalidAiUsageError,
    MonthlyTokenLimit,
    TokenCount,
    usage_month_end,
    usage_month_start,
)

pytestmark = pytest.mark.req("RF-UC-01")

MADRID = ZoneInfo("Europe/Madrid")


def test_cuenta_todo_lo_procesado_cache_incluido():
    tokens = TokenCount(
        input_tokens=1_000,
        output_tokens=300,
        cache_creation_input_tokens=50,
        cache_read_input_tokens=7,
    )
    assert tokens.counted == 1_357
    assert TokenCount().counted == 0


@pytest.mark.parametrize(
    "field",
    ["input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"],
)
def test_los_tokens_no_son_negativos(field):
    with pytest.raises(InvalidAiUsageError, match="negativos"):
        TokenCount(**{field: -1})


def test_cabe_otra_peticion_mientras_lo_consumido_y_lo_reservado_no_llegan_al_limite():
    limit = MonthlyTokenLimit(10_000)
    assert limit.admits(consumed=0, reserved=0)
    assert limit.admits(consumed=9_999, reserved=0)
    assert not limit.admits(consumed=10_000, reserved=0)
    assert limit.admits(consumed=5_000, reserved=4_999)
    assert not limit.admits(consumed=5_000, reserved=5_000)
    # Una petición que ya se pasó del límite no deja entrar otra.
    assert not limit.admits(consumed=12_000, reserved=0)


@pytest.mark.parametrize("tokens", [0, -1])
def test_el_limite_es_positivo(tokens):
    with pytest.raises(InvalidAiUsageError, match="entre 1 y"):
        MonthlyTokenLimit(tokens)


@pytest.mark.parametrize(
    ("now", "start"),
    [
        # 31/10 a las 23:30 UTC ya es 1/11 en Madrid (CET, UTC+1).
        (datetime(2026, 10, 31, 23, 30, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=MADRID)),
        (datetime(2026, 10, 31, 22, 59, tzinfo=UTC), datetime(2026, 10, 1, tzinfo=MADRID)),
        # En verano (CEST, UTC+2).
        (datetime(2026, 7, 15, 12, 0, tzinfo=UTC), datetime(2026, 7, 1, tzinfo=MADRID)),
    ],
)
def test_el_periodo_es_el_mes_natural_en_la_hora_de_espana(now, start):
    assert usage_month_start(now, MADRID) == start


def test_el_periodo_exige_zona_horaria():
    with pytest.raises(InvalidAiUsageError, match="zona horaria"):
        usage_month_start(datetime(2026, 11, 24), MADRID)  # noqa: DTZ001 - el caso que se rechaza


@pytest.mark.req("RF-UC-02")
@pytest.mark.parametrize(
    ("consumed", "percent", "near", "reached"),
    [
        (0, 0, False, False),
        (-5, 0, False, False),
        (7_999, 79, False, False),
        (8_000, 80, True, False),
        (9_999, 99, True, False),
        (10_000, 100, True, True),
        # La petición que entra con margen puede acabar por encima del límite.
        (10_350, 103, True, True),
    ],
)
def test_porcentaje_del_limite_aviso_al_80_y_limite_alcanzado(consumed, percent, near, reached):
    limit = MonthlyTokenLimit(10_000)

    assert limit.percent_used(consumed) == percent
    assert limit.near(consumed) is near
    assert limit.reached(consumed) is reached


@pytest.mark.parametrize(
    ("now", "end"),
    [
        (datetime(2026, 12, 8, 10, 0, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=MADRID)),
        # 31/10 a las 23:30 UTC ya es noviembre en Madrid.
        (datetime(2026, 10, 31, 23, 30, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=MADRID)),
        # Marzo acaba en horario de verano (CEST).
        (datetime(2026, 3, 15, 12, 0, tzinfo=UTC), datetime(2026, 4, 1, tzinfo=MADRID)),
    ],
)
def test_el_periodo_se_renueva_el_dia_1_del_mes_siguiente_en_espana(now, end):
    renewal = usage_month_end(now, MADRID)

    assert renewal == end
    assert renewal.utcoffset() == end.utcoffset()
    assert usage_month_start(renewal, MADRID) == renewal
