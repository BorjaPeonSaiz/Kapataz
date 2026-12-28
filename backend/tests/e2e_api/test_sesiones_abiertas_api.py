"""Ver las sesiones abiertas y cerrarlas (RF-AC-02, K7, ADR-025)."""

from datetime import timedelta
from uuid import uuid4

import pytest

from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import harness

pytestmark = [pytest.mark.req("RF-AC-02"), pytest.mark.owasp("A07")]

EMAIL = "ana@example.com"
SESSIONS = "/api/auth/sessions"
PHONE = (
    "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/142.0.0.0 Mobile Safari/537.36"
)


def _alive(h) -> bool:
    return h.client.get("/api/auth/me").status_code == 200


def _not_found(response) -> None:
    assert response.status_code == 404
    assert response.json()["type"] == "/problemas/sesion-no-encontrada"


@pytest.fixture
def factory():
    return MemoryUnitOfWorkFactory()


def test_se_ven_las_abiertas_con_su_navegador_y_se_cierra_otra(factory):
    with harness(uow_factory=factory) as h, harness(uow_factory=factory) as phone:
        h.register_and_verify(EMAIL)
        phone.client.headers["user-agent"] = PHONE
        h.client.headers["user-agent"] = "algo-raro/1.0"
        h.log_in(EMAIL)
        phone.clock.advance(timedelta(minutes=10))
        phone.log_in(EMAIL)

        listed = h.client.get(SESSIONS).json()["items"]

        # La de esta petición, primero, aunque la otra sea más reciente.
        assert [(s["browser"], s["system"], s["current"]) for s in listed] == [
            (None, None, True),
            ("Chrome", "Android", False),
        ]
        assert set(listed[0]) == {"id", "browser", "system", "last_seen_at", "current"}
        assert listed[1]["last_seen_at"] == "2026-11-12T09:10:00Z"
        # De la cabecera entera no queda nada.
        assert "Pixel" not in repr(factory.state)

        assert h.delete(f"{SESSIONS}/{listed[1]['id']}").status_code == 204
        assert (_alive(h), _alive(phone)) == (True, False)
        assert len(h.client.get(SESSIONS).json()["items"]) == 1
        # Cerrada ya no está.
        _not_found(h.delete(f"{SESSIONS}/{listed[1]['id']}"))


def test_cerrar_todas_las_demas_deja_esta(factory):
    with (
        harness(uow_factory=factory) as h,
        harness(uow_factory=factory) as phone,
        harness(uow_factory=factory) as tablet,
        harness(uow_factory=factory) as stranger,
    ):
        h.register_and_verify(EMAIL)
        stranger.register_and_verify("luis@example.com")
        for session in (h, phone, tablet):
            session.log_in(EMAIL)
        stranger.log_in("luis@example.com")

        assert h.post(f"{SESSIONS}/close-others").status_code == 204

        assert [_alive(s) for s in (h, phone, tablet, stranger)] == [True, False, False, True]


@pytest.mark.owasp("A01")
def test_la_de_otra_persona_no_se_ve_ni_se_cierra(factory):
    with harness(uow_factory=factory) as h, harness(uow_factory=factory) as stranger:
        h.register_and_verify(EMAIL)
        stranger.register_and_verify("luis@example.com")
        h.log_in(EMAIL)
        stranger.log_in("luis@example.com")
        [mine] = h.client.get(SESSIONS).json()["items"]

        assert mine["id"] not in {s["id"] for s in stranger.client.get(SESSIONS).json()["items"]}
        _not_found(stranger.delete(f"{SESSIONS}/{mine['id']}"))
        _not_found(stranger.delete(f"{SESSIONS}/{uuid4()}"))
        assert _alive(h)


def test_una_caducada_no_sale(factory):
    with harness(uow_factory=factory) as h, harness(uow_factory=factory) as phone:
        h.register_and_verify(EMAIL)
        phone.log_in(EMAIL)
        h.clock.advance(timedelta(days=14))
        h.log_in(EMAIL)
        assert [s["current"] for s in h.client.get(SESSIONS).json()["items"]] == [True]
