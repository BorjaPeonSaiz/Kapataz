"""Recuperar la contraseña con un enlace y cambiarla con la sesión abierta (RF-AC-03, ADR-025)."""

from datetime import timedelta

import pytest

from kapataz.api.cookies import CSRF_COOKIE, SESSION_COOKIE
from kapataz.application.ports.email import AccountEmailKind
from kapataz.domain.accounts.tokens import hash_token
from tests.demo_support import enter_demo
from tests.documents_api_support import log_in
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import STRONG_PASSWORD, harness, set_cookie_headers

pytestmark = [pytest.mark.req("RF-AC-03"), pytest.mark.owasp("A07")]

EMAIL = "ana@example.com"
NEW = "otra-contrasena-bien-larga"


def _ask(h, email: str = EMAIL):
    return h.post("/api/auth/request-password-reset", {"email": email})


def _reset(h, token: str, password: str = NEW):
    return h.post("/api/auth/reset-password", {"token": token, "new_password": password})


def _change(h, current: str = STRONG_PASSWORD, new: str = NEW):
    return h.put("/api/auth/password", {"current_password": current, "new_password": new})


def _login(h, password: str):
    return h.post("/api/auth/login", {"email": EMAIL, "password": password})


def _problem(response, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == f"/problemas/{slug}"


# ------------------------------------------------------------ recuperar


def test_recuperar_cambia_la_contrasena_cierra_las_sesiones_y_no_abre_ninguna():
    with harness() as h:
        h.register_and_verify(EMAIL)
        h.log_in(EMAIL)
        assert _ask(h, "  ANA@example.com ").status_code == 202
        token = h.last_reset_token()
        assert h.email.sent[-1].url == f"https://kapataz.test/restablecer?token={token}"

        response = _reset(h, token)

        assert response.status_code == 204
        assert set_cookie_headers(response, SESSION_COOKIE) == []
        assert h.client.get("/api/auth/me").status_code == 401
        [notice] = h.deliver_emails()
        # Avisa del cambio con la página donde se pide otro enlace, sin ningún token.
        assert (notice.kind, str(notice.to), notice.url) == (
            AccountEmailKind.PASSWORD_CHANGED,
            EMAIL,
            "https://kapataz.test/recuperar",
        )
        assert _login(h, STRONG_PASSWORD).status_code == 401
        assert _login(h, NEW).status_code == 204


@pytest.mark.parametrize("email", ["nadie@example.com", "sin-verificar@example.com"])
def test_pedir_el_enlace_responde_igual_sin_cuenta_y_no_envia_nada(email):
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        h.register_and_verify(EMAIL)
        h.post(
            "/api/auth/register",
            {"email": "sin-verificar@example.com", "password": STRONG_PASSWORD},
        )
        h.deliver_emails()
        known, unknown = _ask(h), _ask(h, email)
        queued = list(factory.state.queued_emails.values())[-2:]
        sent = h.deliver_emails()

    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content == b""
    # El mismo trabajo en la petición: las dos se guardan y se encolan.
    assert [kind for kind, _ in queued] == [AccountEmailKind.PASSWORD_RESET] * 2
    assert [str(email.to) for email in sent] == [EMAIL]
    assert factory.state.password_resets[queued[1][1]][0].user_id is None


def test_un_email_mal_escrito_es_422():
    with harness() as h:
        _problem(_ask(h, "no-es-un-email"), 422, "email-no-valido")


def test_el_enlace_sirve_una_vez_y_usar_uno_anula_los_demas():
    with harness() as h:
        h.register_and_verify(EMAIL)
        _ask(h)
        first = h.last_reset_token()
        _ask(h)
        second = h.last_reset_token()

        # Pedir otro no anula el anterior.
        assert _reset(h, first).status_code == 204
        _problem(_reset(h, first, "una-tercera-contrasena"), 400, "enlace-no-valido")
        _problem(_reset(h, second, "una-tercera-contrasena"), 400, "enlace-no-valido")
        assert _login(h, NEW).status_code == 204


def test_el_enlace_dura_una_hora_desde_que_se_envia():
    with harness() as h:
        h.register_and_verify(EMAIL)
        _ask(h)
        h.clock.advance(timedelta(minutes=50))
        token = h.last_reset_token()
        h.clock.advance(timedelta(minutes=59))
        _problem(_reset(h, token, "corta"), 422, "contrasena-debil")
        h.clock.advance(timedelta(minutes=1))
        _problem(_reset(h, token), 400, "enlace-no-valido")
        assert _login(h, STRONG_PASSWORD).status_code == 204


def test_una_contrasena_debil_no_gasta_el_enlace():
    with harness() as h:
        h.register_and_verify(EMAIL)
        _ask(h)
        token = h.last_reset_token()
        _problem(_reset(h, token, "corta"), 422, "contrasena-debil")
        assert _reset(h, token).status_code == 204


def test_un_enlace_de_verificacion_no_sirve_para_recuperar():
    with harness() as h:
        h.post("/api/auth/register", {"email": EMAIL, "password": STRONG_PASSWORD})
        _problem(_reset(h, h.last_verification_token()), 400, "enlace-no-valido")
        _problem(_reset(h, "inventado"), 400, "enlace-no-valido")


@pytest.mark.owasp("A04")
def test_del_enlace_solo_se_guarda_su_resumen():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        h.register_and_verify(EMAIL)
        _ask(h)
        token = h.last_reset_token()

    [(_, stored)] = factory.state.password_resets.values()
    assert stored == hash_token(token)
    assert token not in repr(factory.state)


# ------------------------------------------------------------ cambiar con la sesión abierta


def test_cambiarla_cierra_las_demas_sesiones_y_renueva_la_de_este_dispositivo():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h, harness(uow_factory=factory) as phone:
        h.register_and_verify(EMAIL)
        h.log_in(EMAIL)
        phone.log_in(EMAIL)
        old = h.client.cookies.get(SESSION_COOKIE)

        response = _change(h)

        assert response.status_code == 204
        assert len(set_cookie_headers(response, SESSION_COOKIE)) == 1
        assert len(set_cookie_headers(response, CSRF_COOKIE)) == 1
        assert h.client.cookies.get(SESSION_COOKIE) != old
        assert h.client.get("/api/auth/me").status_code == 200
        assert phone.client.get("/api/auth/me").status_code == 401
        # La cookie de antes tampoco vale en este dispositivo.
        assert [s.revoked_at is None for s, _ in factory.state.sessions.values()].count(True) == 1
        [notice] = h.deliver_emails()
        assert notice.kind is AccountEmailKind.PASSWORD_CHANGED
        assert _login(phone, STRONG_PASSWORD).status_code == 401
        assert _login(phone, NEW).status_code == 204


@pytest.mark.req("RF-AC-02")
def test_con_la_actual_mal_no_cambia_nada_y_cuenta_como_un_fallo():
    """Una sesión robada no sirve para adivinar la contraseña sin límite."""
    with harness() as h:
        h.register_and_verify(EMAIL)
        h.log_in(EMAIL)
        for _ in range(5):
            _problem(_change(h, "contrasena-equivocada"), 422, "contrasena-actual-incorrecta")
        blocked = _change(h)
        _problem(blocked, 429, "demasiados-intentos")
        assert blocked.headers["retry-after"] == "60"
        # La sesión sigue abierta y no sale ningún aviso.
        assert h.client.get("/api/auth/me").status_code == 200
        assert h.deliver_emails() == []
        h.clock.advance(timedelta(minutes=1))
        assert _change(h).status_code == 204


def test_una_contrasena_nueva_debil_no_cambia_nada():
    with harness() as h:
        h.register_and_verify(EMAIL)
        h.log_in(EMAIL)
        _problem(_change(h, new="corta"), 422, "contrasena-debil")
        assert _login(h, STRONG_PASSWORD).status_code == 204


def test_sin_sesion_no_se_cambia():
    with harness() as h:
        h.register_and_verify(EMAIL)
        _problem(_change(h), 401, "no-autenticado")


def test_cambiarla_anula_los_enlaces_de_recuperacion_pendientes():
    with harness() as h:
        h.register_and_verify(EMAIL)
        h.log_in(EMAIL)
        _ask(h)
        token = h.last_reset_token()
        assert _change(h).status_code == 204
        _problem(_reset(h, token, "una-tercera-contrasena"), 400, "enlace-no-valido")


@pytest.mark.req("RF-CF-04")
def test_desde_la_demostracion_la_sesion_nueva_sigue_en_ella():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        assert _change(h).status_code == 204
        assert h.client.get("/api/auth/me").json()["space"] == "demo"
