"""Resumen del email y la IP de los contadores de intentos (ADR-025, RNF-01)."""

import hashlib

import pytest

from kapataz.infrastructure.security.throttle_keys import HmacThrottleKeys

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.owasp("A07")]

KEYS = HmacThrottleKeys("secreto-de-pruebas")


@pytest.mark.req("RNF-01")
def test_el_resumen_lleva_clave_y_no_se_adivina_con_un_sha256():
    email, ip = "ana@example.com", "203.0.113.7"

    for value, digest in ((email, KEYS.email(email)), (ip, KEYS.ip(ip))):
        assert len(digest) == 64
        assert value not in digest
        assert digest != hashlib.sha256(value.encode()).hexdigest()
    assert HmacThrottleKeys("otro-secreto").email(email) != KEYS.email(email)
    # Un email y una IP con el mismo texto no comparten contador.
    assert KEYS.email(ip) != KEYS.ip(ip)
    assert HmacThrottleKeys("secreto-de-pruebas").email(email) == KEYS.email(email)


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("203.0.113.7", "203.0.113.8", False),
        # Quien tiene IPv6 suele tener un /64 entero.
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff:ffff:ffff:ffff", True),
        ("2001:db8:1:2::1", "2001:0db8:0001:0002::0001", True),
        ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
        # Una IPv4 escrita como IPv6 es la misma, y no comparte red con las demás.
        ("203.0.113.7", "::ffff:203.0.113.7", True),
        ("::ffff:203.0.113.7", "::ffff:203.0.113.8", False),
        ("testclient", "", False),
    ],
)
def test_que_direcciones_cuentan_juntas(one, other, same):
    assert (KEYS.ip(one) == KEYS.ip(other)) is same


def test_un_texto_que_no_se_puede_codificar_tambien_se_cuenta():
    assert len(KEYS.email("\ud800@example.com")) == 64
