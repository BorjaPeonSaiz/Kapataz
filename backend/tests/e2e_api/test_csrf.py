"""Protección CSRF por doble envío firmado y ligado a la sesión (ADR-025, F-07)."""

from typing import Any

import pytest

from kapataz.api.cookies import (
    CSRF_COOKIE,
    LOCAL_CSRF_COOKIE,
    LOCAL_SESSION_COOKIE,
    SESSION_COOKIE,
)
from kapataz.api.csrf import CSRF_HEADER, CsrfTokens
from tests.support import (
    STRONG_PASSWORD,
    TEST_SECRET_KEY,
    harness,
    make_settings,
    set_cookie_headers,
)

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.owasp("A01")]

LOGIN = {"email": "ana@example.com", "password": "lo-que-sea-largo"}
EMAIL = "ana@example.com"
# Dominio con el que el cliente de pruebas guarda las cookies de https://testserver.
_TEST_DOMAIN = "testserver.local"


def _replace_cookie(h, name: str, value: str) -> None:
    """Sustituye la cookie como lo haría el servidor, sin dejar dos con el mismo nombre."""
    h.client.cookies.delete(name)
    h.client.cookies.set(name, value, domain=_TEST_DOMAIN)


def test_csrf_entrega_cookie_host_legible_por_js():
    with harness() as h:
        response = h.client.get("/api/auth/csrf")

    assert response.status_code == 204
    [cookie] = set_cookie_headers(response, CSRF_COOKIE)
    assert cookie.startswith("__Host-kapataz_csrf=")
    lowered = cookie.lower()
    assert "httponly" not in lowered
    assert "secure" in lowered
    assert "samesite=lax" in lowered
    assert "path=/" in lowered
    # __Host- exige que no haya Domain.
    assert "domain=" not in lowered


def test_sin_cookie_secure_los_nombres_van_sin_prefijo():
    """En local por http el navegador rechazaría una cookie __Host- sin Secure."""
    settings = make_settings(cookie_secure=False, public_base_url="http://localhost:8000")
    with harness(settings, base_url="http://testserver") as h:
        response = h.client.get("/api/auth/csrf")
        assert set_cookie_headers(response, CSRF_COOKIE) == []
        [cookie] = set_cookie_headers(response, LOCAL_CSRF_COOKIE)
        assert "secure" not in cookie.lower()

        h.register_and_verify(EMAIL)
        login = h.log_in(EMAIL)
        assert login.status_code == 204
        assert set_cookie_headers(login, SESSION_COOKIE) == []
        assert len(set_cookie_headers(login, LOCAL_SESSION_COOKIE)) == 1
        assert h.client.get("/api/auth/me").status_code == 200


def test_con_cookie_secure_no_se_leen_las_cookies_sin_prefijo():
    """Otro subdominio puede fijar «kapataz_csrf», pero nunca una __Host-."""
    tokens = CsrfTokens(TEST_SECRET_KEY)
    with harness() as h:
        planted = tokens.issue(None)
        h.client.cookies.set(LOCAL_CSRF_COOKIE, planted)
        response = h.client.post("/api/auth/login", json=LOGIN, headers={CSRF_HEADER: planted})

    assert response.status_code == 403
    assert response.json()["type"] == "/problemas/csrf-no-valido"


def test_csrf_reutiliza_el_token_vigente():
    with harness() as h:
        h.client.get("/api/auth/csrf")
        first = h.client.cookies.get(CSRF_COOKIE)
        h.client.get("/api/auth/csrf")
        assert h.client.cookies.get(CSRF_COOKIE) == first


def test_mutacion_sin_cabecera_csrf_se_rechaza():
    with harness() as h:
        h.client.get("/api/auth/csrf")
        response = h.client.post("/api/auth/login", json=LOGIN)

    assert response.status_code == 403
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == "/problemas/csrf-no-valido"


def test_mutacion_sin_cookie_csrf_se_rechaza():
    with harness() as h:
        token = CsrfTokens(TEST_SECRET_KEY).issue(None)
        response = h.client.post("/api/auth/login", json=LOGIN, headers={CSRF_HEADER: token})

    assert response.status_code == 403


def test_cabecera_distinta_de_la_cookie_se_rechaza():
    with harness() as h:
        h.client.get("/api/auth/csrf")
        other = CsrfTokens(TEST_SECRET_KEY).issue(None)
        response = h.client.post("/api/auth/login", json=LOGIN, headers={CSRF_HEADER: other})

    assert response.status_code == 403


def test_token_inventado_igual_en_cookie_y_cabecera_se_rechaza():
    """Quien fije cookies en el dominio no puede fabricar un token: va firmado."""
    forged = CsrfTokens("otra-clave-que-no-es-la-del-servidor-000000").issue(None)
    with harness() as h:
        h.client.cookies.set(CSRF_COOKIE, forged)
        response = h.client.post("/api/auth/login", json=LOGIN, headers={CSRF_HEADER: forged})

    assert response.status_code == 403


def test_cabecera_con_caracteres_no_ascii_se_rechaza_sin_error():
    with harness() as h:
        h.client.get("/api/auth/csrf")
        # Una cabecera que no es ASCII: el tipo de httpx no la admite, el navegador sí.
        bad: Any = {CSRF_HEADER: "ñ".encode()}
        response = h.client.post("/api/auth/login", json=LOGIN, headers=bad)

    assert response.status_code == 403


def test_con_csrf_valido_la_peticion_llega_al_caso_de_uso():
    with harness() as h:
        response = h.post("/api/auth/login", LOGIN)

    assert response.status_code == 401


def test_get_no_exige_csrf():
    with harness(make_settings()) as h:
        assert h.client.get("/api/auth/me").status_code == 401


def test_el_token_de_otra_sesion_no_sirve():
    """F-07: un token válido obtenido con la sesión del atacante no vale con la de la víctima."""
    tokens = CsrfTokens(TEST_SECRET_KEY)
    with harness() as h:
        h.register_and_verify(EMAIL)
        assert h.log_in(EMAIL).status_code == 204
        attackers = tokens.issue("cookie-de-sesion-del-atacante")
        _replace_cookie(h, CSRF_COOKIE, attackers)
        response = h.client.post("/api/auth/logout", headers={CSRF_HEADER: attackers})

    assert response.status_code == 403
    assert response.json()["type"] == "/problemas/csrf-no-valido"


def test_el_token_sin_sesion_no_sirve_con_sesion():
    tokens = CsrfTokens(TEST_SECRET_KEY)
    with harness() as h:
        h.register_and_verify(EMAIL)
        h.log_in(EMAIL)
        anonymous = tokens.issue(None)
        _replace_cookie(h, CSRF_COOKIE, anonymous)
        response = h.client.post("/api/auth/logout", headers={CSRF_HEADER: anonymous})

    assert response.status_code == 403


def test_iniciar_y_cerrar_sesion_renuevan_el_token_ligado_a_la_sesion():
    tokens = CsrfTokens(TEST_SECRET_KEY)
    with harness() as h:
        h.register_and_verify(EMAIL)
        before = h.csrf_token()

        login = h.log_in(EMAIL, STRONG_PASSWORD)
        assert login.status_code == 204
        assert len(set_cookie_headers(login, CSRF_COOKIE)) == 1
        session = h.client.cookies.get(SESSION_COOKIE)
        during = h.client.cookies.get(CSRF_COOKIE)
        assert during != before
        assert tokens.is_valid(during, session)
        assert not tokens.is_valid(before, session)
        # La SPA sigue sin pedir otro: el de la respuesta ya sirve.
        assert h.client.get("/api/auth/csrf").status_code == 204
        assert h.client.cookies.get(CSRF_COOKIE) == during

        logout = h.post("/api/auth/logout")
        assert logout.status_code == 204
        after = h.client.cookies.get(CSRF_COOKIE)
        assert tokens.is_valid(after, None)
        assert not tokens.is_valid(after, session)


def test_el_endpoint_csrf_cambia_un_token_de_otra_sesion():
    tokens = CsrfTokens(TEST_SECRET_KEY)
    with harness() as h:
        h.register_and_verify(EMAIL)
        h.log_in(EMAIL)
        session = h.client.cookies.get(SESSION_COOKIE)
        _replace_cookie(h, CSRF_COOKIE, tokens.issue(None))

        assert h.client.get("/api/auth/csrf").status_code == 204
        assert tokens.is_valid(h.client.cookies.get(CSRF_COOKIE), session)
