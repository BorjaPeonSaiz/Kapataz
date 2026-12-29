"""Los ajustes de la plataforma, los precios de un modelo y su sesión (RF-SA-01 a RF-SA-08)."""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from kapataz.application.ports.structured_llm import Effort
from kapataz.application.use_cases.platform.overview import month_cost
from kapataz.domain.ai_usage.model import (
    MAX_TOKEN_LIMIT,
    CostWeights,
    InvalidAiUsageError,
    ModelPrices,
    MonthlyTokenLimit,
    TokenCount,
)
from kapataz.domain.platform.admin import PlatformAdminId, PlatformSession
from kapataz.domain.platform.errors import InvalidPlatformSettingError
from kapataz.domain.platform.settings import (
    EFFORT_LEVELS,
    KnownModel,
    PlatformSetting,
    PlatformSettings,
    needs_code,
    parse_model_name,
    parse_setting,
)
from tests.support import START


def _prices(**changes: str) -> ModelPrices:
    values = {"input": "4", "output": "20", "cache_creation": "5", "cache_read": "0.2"}
    return ModelPrices.parse(**{**values, **changes})


@pytest.mark.req("RF-SA-02", "RF-SA-07", "RF-SA-08")
@pytest.mark.parametrize(
    ("setting", "value", "expected"),
    [
        (PlatformSetting.CLAUDE_MODEL, "modelo-1", True),
        (PlatformSetting.SUPPORT_EMAIL, None, True),
        (PlatformSetting.SUPPORT_EMAIL, "a@example.com", True),
        (PlatformSetting.REGISTRATION_OPEN, "true", True),
        (PlatformSetting.REGISTRATION_OPEN, "false", False),
        (PlatformSetting.EFFORT_CHAT, "high", False),
        (PlatformSetting.GRACE_DAYS, "20", False),
        # Si sube, lo dice la base de datos al escribirlo (S10-42).
        (PlatformSetting.ACCOUNT_TOKEN_LIMIT, "999999999", False),
    ],
)
def test_que_cambios_piden_otra_vez_el_codigo(setting, value, expected):
    assert needs_code(setting, value) is expected


@pytest.mark.req("RF-SA-03", "RF-SA-08")
@pytest.mark.parametrize(
    ("setting", "raw", "stored"),
    [
        (PlatformSetting.GRACE_DAYS, " 7 ", "7"),
        (PlatformSetting.READ_ONLY_DAYS, "365", "365"),
        (PlatformSetting.ACCOUNT_TOKEN_LIMIT, "0010", "10"),
        (PlatformSetting.SUPPORT_EMAIL, " Ayuda@Example.com ", "ayuda@example.com"),
        (PlatformSetting.SUPPORT_EMAIL, "  ", None),
        (PlatformSetting.CLAUDE_MODEL, " modelo-1.5\n", "modelo-1.5"),
    ],
)
def test_un_ajuste_se_guarda_normalizado(setting, raw, stored):
    assert parse_setting(setting, raw) == stored


@pytest.mark.req("RF-SA-03")
@pytest.mark.parametrize("raw", ["6", "366", "", "-7", "7.0", "siete", "٧٧", "9" * 17])
def test_un_plazo_fuera_de_rango_o_que_no_es_un_entero_se_rechaza(raw):
    with pytest.raises(InvalidPlatformSettingError):
        parse_setting(PlatformSetting.GRACE_DAYS, raw)


@pytest.mark.req("RF-SA-02")
@pytest.mark.parametrize("raw", ["", "Con Mayusculas", "a b", "-x", "x" * 101])
def test_un_nombre_de_modelo_raro_se_rechaza(raw):
    with pytest.raises(InvalidPlatformSettingError):
        parse_model_name(raw)


@pytest.mark.req("RF-SA-02")
@pytest.mark.parametrize("price", ["0", "-1", "10000", "0.00001", "NaN", "Infinity", "caro", ""])
def test_un_precio_que_no_vale_se_rechaza(price):
    with pytest.raises(InvalidAiUsageError):
        _prices(input=price)


@pytest.mark.req("RF-SA-03", "RF-UC-01")
def test_los_pesos_salen_de_los_precios_y_redondean_hacia_arriba():
    expected = CostWeights(input=100, output=500, cache_creation=125, cache_read=5)
    assert _prices().weights() == expected
    # 1/3 de céntimo por encima: nunca se cuenta de menos.
    assert _prices(input="3", cache_read="0.1").weights().cache_read == 4


@pytest.mark.req("RF-SA-03", "RF-SA-05")
def test_el_coste_usa_el_precio_de_cada_modelo_y_avisa_del_que_no_tiene():
    settings = PlatformSettings(
        claude_model="nuevo",
        models=(
            KnownModel("nuevo", _prices(), is_allowed=True),
            # Ya no está permitido, pero lo que gastó sigue teniendo precio.
            KnownModel("viejo", _prices(input="1"), is_allowed=False),
        ),
    )
    usage = {
        "nuevo": TokenCount(input_tokens=250_000),
        "viejo": TokenCount(input_tokens=1_000_000),
        "otro": TokenCount(input_tokens=1),
    }
    cost = month_cost(usage, MonthlyTokenLimit(2_500_002), settings)
    assert (cost.dollars, cost.tokens, cost.percent_used) == (Decimal(2), 1_250_001, 50)
    assert cost.unpriced == ("otro",)


@pytest.mark.req("RF-SA-02")
def test_los_niveles_de_effort_son_los_de_la_api_de_claude():
    assert tuple(Effort) == EFFORT_LEVELS


@pytest.mark.req("RF-SA-03")
def test_un_limite_propio_enorme_se_rechaza():
    with pytest.raises(InvalidAiUsageError):
        MonthlyTokenLimit(MAX_TOKEN_LIMIT + 1)


@pytest.mark.req("RF-SA-02")
def test_el_opus_que_ya_se_usa_no_se_avisa():
    assert PlatformSettings(claude_model="a", newest_opus="a").opus_to_review is None
    assert PlatformSettings(claude_model="a", newest_opus="b").opus_to_review == "b"
    assert PlatformSettings(claude_model="a").opus_to_review is None


@pytest.mark.req("RF-SA-01")
@pytest.mark.owasp("A07")
def test_usar_la_sesion_no_la_alarga_mas_alla_de_las_ocho_horas():
    session = PlatformSession.open(uuid4(), PlatformAdminId(uuid4()), START)
    assert session.touched(START + timedelta(seconds=59)) is None
    late = START + timedelta(hours=7, minutes=59)
    touched = session.touched(late)
    assert touched is not None
    assert touched.is_usable(late)
    assert not touched.is_usable(START + timedelta(hours=8))
    assert not session.is_usable(START + timedelta(minutes=30))
