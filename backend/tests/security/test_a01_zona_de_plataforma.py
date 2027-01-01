"""A01: la zona de superadministración no existe para nadie más (RF-SA-01, ADR-031, K8)."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from kapataz.api.csrf import CSRF_HEADER
from kapataz.api.platform_gate import SESSION_PATH
from kapataz.application.ports.email import AccountEmailKind
from tests.fakes.memory_uow import MemoryAuthThrottles
from tests.platform_support import ADMIN_EMAIL, ADMIN_PASSWORD, Zone, zone_routes
from tests.support import STRONG_PASSWORD, harness, set_cookie_headers

pytestmark = [pytest.mark.req("RF-SA-01"), pytest.mark.owasp("A01")]

NOWHERE = "/api/no-existe"


def _visible(response) -> tuple[object, ...]:
    """Todo lo que ve quien llama, menos el id de la petición."""
    headers = {k: v for k, v in response.headers.items() if k.lower() != "x-request-id"}
    return response.status_code, response.content, headers


@pytest.mark.parametrize("is_client", [True, False], ids=["con-sesion-de-cliente", "sin-sesion"])
def test_a01_admin_404_para_clientes(is_client):
    with harness() as h:
        Zone(h)
        if is_client:
            h.register_and_verify("ana@example.com")
            assert h.log_in("ana@example.com").status_code == 204
        routes = [*zone_routes(), ("GET", "/api/platform/otra"), ("GET", "/api/platform")]
        assert len(routes) > 14
        for method in ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            missing = _visible(h.client.request(method, NOWHERE, headers=h.write_headers()))
            assert missing[0] == 404
            for _, path in routes:
                response = h.client.request(method, path, headers=h.write_headers())
                assert _visible(response) == missing, (method, path)
                # Tampoco con un cuerpo, válido o no: no se llega a leer.
                if method in {"POST", "PUT"}:
                    response = h.client.request(
                        method, path, content=b"{no es json", headers=h.write_headers()
                    )
                    assert _visible(response) == missing, (method, path)


def test_sin_csrf_la_zona_responde_lo_mismo_que_una_ruta_que_no_existe():
    with harness() as h:
        Zone(h)
        for method, path in zone_routes():
            if method == "GET":
                continue
            assert _visible(h.client.request(method, path)) == _visible(
                h.client.request(method, NOWHERE)
            )


@pytest.mark.owasp("A07")
def test_sin_totp_no_se_entra_y_ningun_fallo_dice_cual_era():
    with harness() as h:
        zone = Zone(h)
        missing = _visible(h.post(NOWHERE))
        attempts = [
            zone.log_in(code=""),
            zone.log_in(code="000000"),
            zone.log_in(password="otra-contrasena-larga"),
            zone.log_in(email="nadie@example.com"),
            zone.log_in(email="no-es-un-email"),
            zone.log_in(code=None),
            zone.log_in(de_mas=1),
            h.post(SESSION_PATH, {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}),
            h.post(SESSION_PATH),
        ]
        assert [_visible(response) for response in attempts] == [missing] * len(attempts)
        assert h.client.get(SESSION_PATH).status_code == 404


@pytest.mark.parametrize("password", [ADMIN_PASSWORD, "otra-contrasena-larga"])
def test_un_error_nuestro_al_entrar_tampoco_delata_la_zona(password, captured_logs):
    """Con el secreto cifrado con otra clave, como si ``SECOND_FACTOR_KEY`` hubiera cambiado."""
    with harness() as h:
        zone = Zone(h)
        admins = h.memory_uow.state.platform_admins
        for admin_id, admin in admins.items():
            admins[admin_id] = replace(admin, encrypted_secret=b"no-se-puede-descifrar")

        assert _visible(zone.log_in(password=password)) == _visible(h.post(NOWHERE))
    has_failed = "acceso_a_la_plataforma_fallido" in captured_logs.getvalue()
    assert has_failed is (password == ADMIN_PASSWORD)


@pytest.mark.owasp("A07")
def test_un_codigo_usado_no_abre_otra_sesion():
    with harness() as h:
        zone = Zone(h)
        code = zone.code()
        assert zone.log_in(code=code).status_code == 204
        assert zone.log_in(code=code).status_code == 404


@pytest.mark.owasp("A07")
def test_el_limite_de_intentos_tambien_responde_404_y_no_deja_entrar():
    with harness() as h:
        zone = Zone(h)
        failed = [zone.log_in(password="otra-contrasena-larga") for _ in range(8)]
        good = zone.log_in()
        assert {response.status_code for response in [*failed, good]} == {404}
        assert "retry-after" not in good.headers
        # Con otros contadores: la misma persona sigue entrando en su cuenta de cliente.
        h.register_and_verify(ADMIN_EMAIL)
        assert h.log_in(ADMIN_EMAIL).status_code == 204
        h.clock.advance(timedelta(hours=1))
        assert zone.log_in().status_code == 204


@pytest.mark.owasp("A07")
def test_la_sesion_caduca_a_los_30_minutos_sin_uso_y_a_las_8_horas():
    with harness() as h:
        zone = Zone(h).enter()
        h.clock.advance(timedelta(minutes=29))
        assert zone.get("session")["email"] == ADMIN_EMAIL
        h.clock.advance(timedelta(minutes=31))
        assert zone.call("GET", "session").status_code == 404

        zone.enter()
        for _ in range(23):
            h.clock.advance(timedelta(minutes=20))
            assert zone.call("GET", "session").status_code == 200
        h.clock.advance(timedelta(minutes=20))
        assert zone.call("GET", "session").status_code == 404


def test_las_sesiones_de_cliente_y_de_plataforma_no_se_mezclan():
    """Ni aunque el token se copie de una cookie a la otra, con el mismo email."""
    with harness() as h:
        h.register_and_verify(ADMIN_EMAIL)
        h.log_in(ADMIN_EMAIL)
        client_token = h.client.cookies[h.cookies.session_name]
        zone = Zone(h).enter()
        platform_token = h.client.cookies[zone.cookies.session_name]
        # Las dos a la vez, cada una en lo suyo.
        assert h.client.get("/api/auth/me").status_code == 200
        assert zone.call("GET", "session").status_code == 200

        h.client.cookies.clear()
        as_client = {"cookie": f"{h.cookies.session_name}={platform_token}"}
        as_admin = {"cookie": f"{zone.cookies.session_name}={client_token}"}
        assert h.client.get("/api/auth/me", headers=as_client).status_code == 401
        assert h.client.get(SESSION_PATH, headers=as_admin).status_code == 404


def test_una_escritura_en_la_zona_pide_su_csrf_y_no_el_de_cliente():
    with harness() as h:
        zone = Zone(h).enter()
        body = {"value": "30"}
        path = "/api/platform/settings/grace_days"
        with_client_csrf = h.client.put(path, json=body, headers=h.write_headers())
        assert with_client_csrf.status_code == 404
        assert h.client.put(path, json=body).status_code == 403
        assert h.memory_uow.state.platform_changes.keys() == {0}
        assert zone.set("grace_days", "30").status_code == 200
        # Y el de la zona no vale para las rutas de un cliente.
        token = h.client.cookies[zone.cookies.csrf_name]
        logout = h.client.post("/api/auth/logout", headers={CSRF_HEADER: token})
        assert logout.status_code == 403


def test_las_cookies_de_la_zona_son_propias_y_estrictas():
    with harness() as h:
        zone = Zone(h)
        response = zone.log_in()
        [session] = set_cookie_headers(response, "__Host-kapataz_platform_session")
        [csrf] = set_cookie_headers(response, "__Host-kapataz_platform_csrf")
        for cookie in (session.lower(), csrf.lower()):
            assert "samesite=strict" in cookie
            assert "secure" in cookie
            assert "path=/" in cookie
            assert "max-age=28800" in cookie
        assert "httponly" in session.lower()
        assert "httponly" not in csrf.lower()

        assert zone.call("DELETE", "session").status_code == 204
        assert zone.cookies.session_name not in h.client.cookies


def test_salir_cierra_la_sesion_tambien_para_quien_copio_la_cookie():
    with harness() as h:
        zone = Zone(h).enter()
        token = h.client.cookies[zone.cookies.session_name]
        assert zone.call("DELETE", "session").status_code == 204
        copied = {"cookie": f"{zone.cookies.session_name}={token}"}
        assert h.client.get(SESSION_PATH, headers=copied).status_code == 404


def test_el_rol_no_se_consigue_por_la_api_ni_por_el_registro():
    """Registrarse con el email del superadministrador da una cuenta normal, sin la zona."""
    with harness() as h:
        zone = Zone(h)
        for extra in ({"role": "admin"}, {"is_platform_admin": True}):
            body = {"email": ADMIN_EMAIL, "password": STRONG_PASSWORD, **extra}
            h.post("/api/auth/register", body)
        h.register_and_verify(ADMIN_EMAIL)
        h.log_in(ADMIN_EMAIL)
        assert h.client.get(SESSION_PATH).status_code == 404
        assert zone.log_in(password=STRONG_PASSWORD).status_code == 404
        assert "platform" not in h.client.get("/api/auth/me").text
        assert len(h.memory_uow.state.platform_admins) == 1


def test_el_contrato_de_la_app_no_menciona_la_zona():
    with harness() as h:
        contract = json.dumps(h.app.openapi()).lower()
    assert "/api/platform" not in contract
    assert "superadministraci" not in contract


@pytest.mark.owasp("A09")
def test_el_log_distingue_un_codigo_malo_con_la_contrasena_buena(captured_logs):
    """S10-39: quien falla el código tiene ya la contraseña. Fuera, el mismo 404."""

    def logged() -> int:
        return captured_logs.getvalue().count("codigo_de_la_plataforma_rechazado")

    with harness() as h:
        zone = Zone(h)
        zone.log_in(password="otra-contrasena-larga")
        assert logged() == 0
        zone.log_in(code="000000")
        assert logged() == 1
        zone.enter()
        assert zone.set("support_email", "soporte@example.com", code="000000").status_code == 422
        assert logged() == 2


@pytest.mark.owasp("A09")
def test_ni_el_email_ni_el_codigo_llegan_a_los_logs(captured_logs):
    with harness() as h:
        zone = Zone(h)
        code = zone.code()
        zone.log_in(code=code, password="otra-contrasena-larga")
        zone.enter()
        zone.call("GET", "accounts?search=ana@example.com")
    output = captured_logs.getvalue()
    assert "acceso_a_la_plataforma_rechazado" in output
    for secret in (ADMIN_EMAIL, ADMIN_PASSWORD, code, "otra-contrasena-larga", "ana@example.com"):
        assert secret not in output


@pytest.mark.owasp("A09")
def test_cada_cinco_codigos_malos_con_la_contrasena_buena_se_avisa_por_email():
    """S10-39. Cuentan los de la entrada y los de un cambio, y acertar no los borra."""

    def kinds() -> list[AccountEmailKind]:
        sent = h.deliver_emails()
        assert {str(email.to) for email in sent} <= {ADMIN_EMAIL}
        return [email.kind for email in sent]

    with harness() as h:
        zone = Zone(h)
        for _ in range(3):
            assert zone.log_in(code="000000").status_code == 404
        # Ni una contraseña mala ni un email que no es de nadie cuentan.
        zone.log_in(password="otra-contrasena-larga")
        zone.log_in(email="nadie@example.com")
        zone.enter()
        address = "soporte@example.com"
        assert zone.set("support_email", address, code="000000").status_code == 422
        # Sin código no se ha probado ninguno.
        assert zone.set("support_email", address).status_code == 422
        assert kinds() == []
        assert zone.set("support_email", address, code="000000").status_code == 422
        assert kinds() == [AccountEmailKind.PLATFORM_CODE_FAILED]
        assert zone.set("support_email", address, code="000000").status_code == 422
        assert kinds() == []


@pytest.mark.owasp("A07")
def test_fallar_la_contrasena_hace_las_mismas_consultas_que_fallar_el_codigo(monkeypatch):
    """S10-39: lo que tarda la respuesta no dice que la contraseña era buena."""
    with harness() as h:
        zone = Zone(h)
        touched: list[tuple[str, str]] = []

        def spy(name: str) -> None:
            original = getattr(MemoryAuthThrottles, name)

            async def spied(self, key, *args):
                touched.append((name, key.scope.value))
                return await original(self, key, *args)

            monkeypatch.setattr(MemoryAuthThrottles, name, spied)

        spy("lock")
        spy("save")
        seen = []
        for wrong in ({"code": "000000"}, {"password": "otra-contrasena-larga"}):
            touched.clear()
            assert zone.log_in(**wrong).status_code == 404
            seen.append(list(touched))
        assert seen[0] == seen[1]
        assert {("lock", "platform_alert"), ("save", "platform_alert")} <= set(seen[0])
