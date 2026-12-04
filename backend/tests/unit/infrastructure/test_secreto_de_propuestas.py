"""El secreto de las propuestas del agente: propio, largo y obligatorio en producción (ADR-018).

``PENDING_ACTION_SECRET`` firma las ``PendingAction`` (``HmacPendingActionSigner``).
No se comparte con ``SECRET_KEY``; en local, sin él, cada proceso usa uno
aleatorio, y nunca se deriva de otro secreto.
"""

import pytest
from pydantic import ValidationError

from kapataz.bootstrap import build_pending_action_signer
from kapataz.infrastructure.security.pending_action_signer import HmacPendingActionSigner
from tests.support import TEST_PENDING_ACTION_SECRET, TEST_SECRET_KEY, make_settings

pytestmark = pytest.mark.req("RN-04")

_MESSAGE = b"propuesta canonica"


def test_firma_con_el_secreto_configurado():
    signer = build_pending_action_signer(make_settings())
    expected = HmacPendingActionSigner(TEST_PENDING_ACTION_SECRET.encode())

    assert signer.sign(_MESSAGE) == expected.sign(_MESSAGE)
    assert signer.verify(_MESSAGE, expected.sign(_MESSAGE))


def test_en_local_sin_secreto_cada_proceso_usa_uno_aleatorio():
    settings = make_settings(pending_action_secret=None)
    first = build_pending_action_signer(settings)
    second = build_pending_action_signer(settings)

    # Ni el mismo entre arranques ni derivado de SECRET_KEY.
    assert not second.verify(_MESSAGE, first.sign(_MESSAGE))
    derived = HmacPendingActionSigner(TEST_SECRET_KEY.encode())
    assert not derived.verify(_MESSAGE, first.sign(_MESSAGE))


@pytest.mark.owasp("A02")
def test_en_produccion_es_obligatorio():
    with pytest.raises(ValueError, match="PENDING_ACTION_SECRET"):
        make_settings(app_env="production", pending_action_secret=None)


@pytest.mark.owasp("A04")
def test_necesita_32_bytes_y_no_aparece_en_el_error():
    short = "corto-" + "x" * 25  # 31 bytes

    with pytest.raises(ValidationError) as rejected:
        make_settings(pending_action_secret=short)

    assert "32 bytes" in str(rejected.value)
    assert short not in str(rejected.value)
    # 32 bytes con acentos cuentan en UTF-8, no en caracteres.
    make_settings(pending_action_secret="ñ" * 16)


@pytest.mark.owasp("A04")
def test_no_puede_ser_el_de_las_sesiones():
    with pytest.raises(ValueError, match="SECRET_KEY"):
        make_settings(pending_action_secret=TEST_SECRET_KEY)
