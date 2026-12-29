"""Códigos, cifrado y clave del segundo factor (RF-AC-04, P-03, K5, ADR-025)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from kapataz.application.ports.second_factor import SecondFactorKeyError
from kapataz.bootstrap import build_second_factor_codes
from kapataz.domain.accounts.model import UserId
from kapataz.domain.accounts.second_factor import is_totp_code, normalize_code
from kapataz.infrastructure.pdf.qr_matrix import ReportLabQrEncoder
from kapataz.infrastructure.security.second_factor_codes import TotpSecondFactorCodes
from tests.support import TEST_PENDING_ACTION_SECRET, TEST_SECRET_KEY, make_settings

pytestmark = [pytest.mark.req("RF-AC-04"), pytest.mark.owasp("A04")]

ANA = UserId(UUID("11111111-1111-4111-8111-111111111111"))
LUIS = UserId(UUID("22222222-2222-4222-8222-222222222222"))
CODES = TotpSecondFactorCodes("una-clave")
# RFC 6238, apéndice B: «12345678901234567890» en base 32, con las 6 últimas cifras.
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # gitleaks:allow (vector público de la RFC)


@pytest.mark.parametrize(
    ("seconds", "code"),
    [(59, "287082"), (1_111_111_109, "081804"), (1_234_567_890, "005924")],
)
def test_calcula_los_codigos_de_la_rfc_6238(seconds, code):
    at = datetime.fromtimestamp(seconds, UTC)
    assert CODES.matching_step(RFC_SECRET, code, at) == seconds // 30
    # El paso es el del código, no el de la hora en que llega.
    assert CODES.matching_step(RFC_SECRET, code, at + timedelta(seconds=30)) == seconds // 30
    assert CODES.matching_step(RFC_SECRET, code, at + timedelta(seconds=60)) is None


def test_el_secreto_cifrado_solo_se_abre_con_su_clave_y_para_su_usuario():
    secret = CODES.new_secret()
    sealed = CODES.encrypt(secret, ANA)

    assert CODES.decrypt(sealed, ANA) == secret
    assert secret.encode() not in sealed
    # Dos veces lo mismo no da lo mismo.
    assert CODES.encrypt(secret, ANA) != sealed
    changed = sealed[:-1] + bytes([sealed[-1] ^ 1])
    for codes, value, user in (
        (CODES, sealed, LUIS),
        (TotpSecondFactorCodes("otra-clave"), sealed, ANA),
        (CODES, changed, ANA),
        (CODES, b"", ANA),
    ):
        with pytest.raises(SecondFactorKeyError):
            codes.decrypt(value, user)


def test_los_codigos_de_recuperacion_no_se_confunden_con_los_de_la_app():
    code = CODES.new_recovery_code()
    assert len(code) == 11
    assert not is_totp_code(normalize_code(code))
    assert is_totp_code(normalize_code(" 123 456 "))
    # Cifras de otro alfabeto no son un código: ``\d`` las admitiría.
    assert not is_totp_code("١٢٣٤٥٦")
    plain = normalize_code(code)
    assert CODES.recovery_code_hash(plain, ANA) != CODES.recovery_code_hash(plain, LUIS)
    other_key = TotpSecondFactorCodes("otra-clave")
    assert CODES.recovery_code_hash(plain, ANA) != other_key.recovery_code_hash(plain, ANA)


def test_el_qr_es_cuadrado_y_lleva_sus_tres_esquinas():
    rows = ReportLabQrEncoder().matrix(CODES.app_uri(CODES.new_secret(), "ana@example.com"))
    size = len(rows)
    assert {len(row) for row in rows} == {size}
    assert set("".join(rows)) == {"0", "1"}
    # El borde de cada marca de posición: siete cuadros oscuros.
    for row, start in ((0, 0), (0, size - 7), (size - 1, 0)):
        assert rows[row][start : start + 7] == "1111111"


# ------------------------------------------------------------ la clave


def test_en_local_sin_clave_sale_de_secret_key_y_sobrevive_a_un_reinicio():
    settings = make_settings(second_factor_key=None)
    sealed = build_second_factor_codes(settings).encrypt("ABC", ANA)
    assert build_second_factor_codes(settings).decrypt(sealed, ANA) == "ABC"
    with pytest.raises(SecondFactorKeyError):
        build_second_factor_codes(make_settings()).decrypt(sealed, ANA)


def test_en_produccion_es_obligatoria_en_la_api_y_no_en_el_worker():
    """S10-36: quien no la usa no la recibe, así que no puede ser obligatoria al leer."""
    without_key = make_settings(app_env="production", second_factor_key=None)
    with pytest.raises(ValueError, match="SECOND_FACTOR_KEY"):
        build_second_factor_codes(without_key)
    assert build_second_factor_codes(make_settings(app_env="production"))


@pytest.mark.parametrize("key", ["corta", TEST_SECRET_KEY, TEST_PENDING_ACTION_SECRET])
def test_ni_corta_ni_compartida_con_otra(key):
    with pytest.raises(ValidationError, match="SECOND_FACTOR_KEY") as error:
        make_settings(second_factor_key=key)
    assert key not in str(error.value)
