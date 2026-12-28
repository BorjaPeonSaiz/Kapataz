"""El segundo factor por la API: activarlo, entrar con él y quitarlo (RF-AC-04, P-03, ADR-025)."""

from datetime import timedelta

import pytest

from kapataz.api.cookies import CSRF_COOKIE, DEVICE_COOKIE, LOGIN_COOKIE, SESSION_COOKIE
from kapataz.application.ports.email import AccountEmailKind
from tests.access_support import totp_code
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.second_factor_support import (
    activate,
    code_now,
    code_step,
    confirm,
    password_step,
    prepare,
)
from tests.support import STRONG_PASSWORD, harness, set_cookie_headers

pytestmark = [pytest.mark.req("RF-AC-04"), pytest.mark.owasp("A07")]

EMAIL = "ana@example.com"
NEW = "otra-contrasena-bien-larga"
STATUS = "/api/auth/second-factor"


def _problem(response, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == f"/problemas/{slug}"


def _enter(h) -> None:
    h.register_and_verify(EMAIL)
    assert h.log_in(EMAIL).status_code == 204
    h.deliver_emails()


def _with_second_factor(h) -> tuple[str, list[str]]:
    _enter(h)
    secret, codes = activate(h)
    assert h.post("/api/auth/logout").status_code == 204
    return secret, codes


def _wrong(code: str) -> str:
    return f"{(int(code) + 500_000) % 1_000_000:06d}"


# ------------------------------------------------------------ activarlo


def test_se_activa_con_la_contrasena_y_un_codigo_y_da_diez_de_recuperacion():
    with harness() as h:
        _enter(h)
        assert h.client.get(STATUS).json() == {"active": False, "recovery_codes_left": 0}

        setup = prepare(h)
        assert setup["app_uri"].startswith("otpauth://totp/Kapataz:ana%40example.com?")
        assert f"secret={setup['secret']}" in setup["app_uri"]
        size = len(setup["qr"])
        assert size > 20
        assert {len(row) for row in setup["qr"]} == {size}
        # Preparado no es activado: nada cambia al entrar.
        assert h.client.get(STATUS).json()["active"] is False
        assert password_step(h, EMAIL).status_code == 204

        code = code_now(h, setup["secret"])
        _problem(confirm(h, "activate", code, "no-es-esta"), 422, "contrasena-actual-incorrecta")
        _problem(confirm(h, "activate", _wrong(code)), 422, "segundo-factor-incorrecto")
        activated = confirm(h, "activate", code)

        assert activated.status_code == 200
        assert activated.headers["cache-control"] == "no-store"
        codes = activated.json()["recovery_codes"]
        assert len(set(codes)) == 10
        assert h.client.get(STATUS).json() == {"active": True, "recovery_codes_left": 10}


def test_la_ultima_clave_preparada_es_la_que_vale():
    with harness() as h:
        _enter(h)
        old, new = prepare(h)["secret"], prepare(h)["secret"]
        _problem(confirm(h, "activate", code_now(h, old)), 422, "segundo-factor-incorrecto")
        assert confirm(h, "activate", code_now(h, new)).status_code == 200


def test_una_pestana_por_detras_recibe_un_409():
    with harness() as h:
        _enter(h)
        for action in ("activate", "disable", "recovery-codes"):
            _problem(confirm(h, action, "123456"), 409, "segundo-factor-cambiado")
        secret, _ = activate(h)
        _problem(confirm(h, "activate", code_now(h, secret)), 409, "segundo-factor-cambiado")
        # Con uno activo no se prepara otro: sin el código, una sesión robada lo cambiaría.
        _problem(h.post(f"{STATUS}/setup"), 409, "segundo-factor-cambiado")


# ------------------------------------------------------------ entrar


def test_la_contrasena_sola_no_abre_ninguna_ruta():
    with harness() as h:
        secret, _ = _with_second_factor(h)

        half = password_step(h, EMAIL)

        assert half.status_code == 202
        assert half.content == b""
        assert set_cookie_headers(half, SESSION_COOKIE) == []
        # Con la contraseña sola, este navegador no pasa a ser conocido (S10-32).
        assert set_cookie_headers(half, DEVICE_COOKIE) == []
        [cookie] = set_cookie_headers(half, LOGIN_COOKIE)
        assert "HttpOnly" in cookie
        assert "Secure" in cookie
        assert "Max-Age=300" in cookie
        assert h.client.get("/api/auth/me").status_code == 401
        # Tampoco puesta en la cookie de sesión.
        token = h.client.cookies.get(LOGIN_COOKIE)
        stolen = {"cookie": f"{SESSION_COOKIE}={token}"}
        h.client.cookies.clear()
        assert h.client.get("/api/auth/me", headers=stolen).status_code == 401

        assert password_step(h, EMAIL).status_code == 202
        entered = code_step(h, code_now(h, secret))
        assert entered.status_code == 200
        assert entered.json() == {"recovery_codes_left": None}
        assert len(set_cookie_headers(entered, SESSION_COOKIE)) == 1
        assert len(set_cookie_headers(entered, CSRF_COOKIE)) == 1
        assert len(set_cookie_headers(entered, DEVICE_COOKIE)) == 1
        assert h.client.cookies.get(LOGIN_COOKIE) is None
        assert h.client.get("/api/auth/me").status_code == 200


def test_un_codigo_no_vale_dos_veces():
    with harness() as h:
        secret, _ = _with_second_factor(h)
        code = code_now(h, secret)
        password_step(h, EMAIL)
        assert code_step(h, code).status_code == 200
        # Ni volviendo a poner la contraseña, dentro de su margen.
        password_step(h, EMAIL)
        _problem(code_step(h, code), 422, "segundo-factor-incorrecto")
        # Uno de un paso anterior al último usado, tampoco.
        previous = totp_code(secret, h.clock.now() - timedelta(seconds=30))
        _problem(code_step(h, previous), 422, "segundo-factor-incorrecto")
        assert code_step(h, code_now(h, secret)).status_code == 200


@pytest.mark.parametrize(("steps", "status"), [(-2, 422), (-1, 200), (1, 200), (2, 422)])
def test_un_paso_de_margen_a_cada_lado(steps, status):
    with harness() as h:
        secret, _ = _with_second_factor(h)
        h.clock.advance(timedelta(minutes=2))
        password_step(h, EMAIL)
        code = totp_code(secret, h.clock.now() + timedelta(seconds=30 * steps))
        assert code_step(h, code).status_code == status


def test_un_codigo_de_recuperacion_sirve_una_vez_y_dice_cuantos_quedan():
    with harness() as h:
        _, codes = _with_second_factor(h)
        password_step(h, EMAIL)
        written = f" {codes[3].lower().replace('-', ' ')} "
        entered = code_step(h, written)
        assert (entered.status_code, entered.json()) == (200, {"recovery_codes_left": 9})
        password_step(h, EMAIL)
        _problem(code_step(h, codes[3]), 422, "segundo-factor-incorrecto")
        assert code_step(h, codes[4]).json() == {"recovery_codes_left": 8}


def test_la_entrada_a_medias_dura_cinco_minutos():
    with harness() as h:
        secret, _ = _with_second_factor(h)
        password_step(h, EMAIL)
        h.clock.advance(timedelta(minutes=5))
        # Con la cookie todavía en el navegador.
        _problem(code_step(h, code_now(h, secret)), 401, "segundo-factor-caducado")


def test_sin_entrada_a_medias_no_hay_nada_que_completar():
    with harness() as h:
        secret, _ = _with_second_factor(h)
        _problem(code_step(h, code_now(h, secret)), 401, "segundo-factor-caducado")


def test_al_quinto_fallo_se_anula_y_avisa_por_email():
    with harness() as h:
        secret, _ = _with_second_factor(h)
        password_step(h, EMAIL)
        wrong = _wrong(code_now(h, secret))
        for _ in range(4):
            _problem(code_step(h, wrong), 422, "segundo-factor-incorrecto")
        assert h.deliver_emails() == []

        _problem(code_step(h, wrong), 401, "segundo-factor-caducado")

        [notice] = h.deliver_emails()
        assert (notice.kind, str(notice.to), notice.url) == (
            AccountEmailKind.SECOND_FACTOR_BLOCKED,
            EMAIL,
            "https://kapataz.test/recuperar",
        )
        # Ni el bueno vale ya en esa; hay que volver a la contraseña.
        good = totp_code(secret, h.clock.now() + timedelta(seconds=30))
        _problem(code_step(h, good), 401, "segundo-factor-caducado")
        password_step(h, EMAIL)
        # Y desde ese sitio, esperar como con la contraseña.
        _problem(code_step(h, wrong), 429, "demasiados-intentos")
        h.clock.advance(timedelta(minutes=1))
        assert code_step(h, code_now(h, secret)).status_code == 200


def test_yendo_despacio_tambien_se_avisa():
    """Cuatro por hora no bloquean nada, pero al quinto del día sale el email."""
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        _with_second_factor(h)
        _fail_codes(factory, h, 4, host=1)
        h.clock.advance(timedelta(hours=2))
        assert h.deliver_emails() == []
        _fail_codes(factory, h, 1, host=2)
        assert [e.kind for e in h.deliver_emails()] == [AccountEmailKind.SECOND_FACTOR_BLOCKED]


def test_los_codigos_fallados_en_ajustes_tambien_avisan():
    with harness() as h:
        _enter(h)
        secret, _ = activate(h)
        wrong = _wrong(code_now(h, secret))
        for _ in range(4):
            _problem(confirm(h, "recovery-codes", wrong), 422, "segundo-factor-incorrecto")
        assert h.deliver_emails() == []
        _problem(confirm(h, "disable", wrong), 422, "segundo-factor-incorrecto")
        assert [e.kind for e in h.deliver_emails()] == [AccountEmailKind.SECOND_FACTOR_BLOCKED]


def test_empezar_otra_entrada_antes_del_quinto_fallo_no_esconde_el_aviso():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        _with_second_factor(h)
        _fail_codes(factory, h, 4, host=1)
        assert h.deliver_emails() == []
        _fail_codes(factory, h, 4, host=2)
        assert [e.kind for e in h.deliver_emails()] == [AccountEmailKind.SECOND_FACTOR_BLOCKED]


def test_la_sesion_que_habia_sigue_hasta_que_se_completa_la_nueva():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        _enter(h)
        secret, _ = activate(h)
        password_step(h, EMAIL)
        assert h.client.get("/api/auth/me").status_code == 200
        assert code_step(h, code_now(h, secret)).status_code == 200
        alive = [s for s, _ in factory.state.sessions.values() if s.revoked_at is None]
        assert len(alive) == 1


# ------------------------------------------------------------ el límite de códigos


def _fail_codes(factory, secret_source, times: int, host: int) -> None:
    """Desde otra IP, con la contraseña buena y códigos malos, sin gastar cada entrada."""
    with harness(uow_factory=factory, client_ip=f"198.51.100.{host}") as h:
        h.clock.advance(secret_source.clock.now() - h.clock.now())
        for number in range(times):
            if number % 4 == 0:
                assert password_step(h, EMAIL).status_code == 202
            _problem(code_step(h, "ABCDE-FGHJK"), 422, "segundo-factor-incorrecto")


@pytest.mark.parametrize("path", ["contrasena", "recuperacion", "dispositivo-conocido"])
def test_a07_nada_da_mas_intentos_de_codigo(path):
    """Veinte por hora y cuenta: ni con la contraseña, ni con el email, ni con la cookie."""
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        secret, _ = _with_second_factor(h)
        for host in range(5):
            _fail_codes(factory, h, 4, host)
        password = STRONG_PASSWORD
        if path == "recuperacion":
            h.post("/api/auth/request-password-reset", {"email": EMAIL})
            body = {"token": h.last_reset_token(), "new_password": NEW}
            assert h.post("/api/auth/reset-password", body).status_code == 204
            password = NEW
        if path != "dispositivo-conocido":
            h.client.cookies.clear()

        # La contraseña entra siempre: lo que está bloqueado es el código.
        assert password_step(h, EMAIL, password).status_code == 202
        blocked = code_step(h, code_now(h, secret))
        _problem(blocked, 429, "demasiados-intentos")
        assert 0 < int(blocked.headers["retry-after"]) <= 15 * 60

        h.clock.advance(timedelta(minutes=15))
        assert password_step(h, EMAIL, password).status_code == 202
        assert code_step(h, code_now(h, secret)).status_code == 200


def test_fallar_codigos_no_bloquea_la_contrasena():
    with harness() as h:
        _with_second_factor(h)
        for _ in range(2):
            password_step(h, EMAIL)
            for _ in range(4):
                code_step(h, "000000")
        assert password_step(h, EMAIL).status_code == 202


# ------------------------------------------------------------ la contraseña


def test_recuperar_la_contrasena_no_lo_quita_y_anula_la_entrada_a_medias():
    with harness() as h:
        secret, _ = _with_second_factor(h)
        password_step(h, EMAIL)
        h.post("/api/auth/request-password-reset", {"email": EMAIL})
        body = {"token": h.last_reset_token(), "new_password": NEW}
        assert h.post("/api/auth/reset-password", body).status_code == 204

        _problem(code_step(h, code_now(h, secret)), 401, "segundo-factor-caducado")
        assert password_step(h, EMAIL, NEW).status_code == 202
        assert code_step(h, code_now(h, secret)).status_code == 200


# ------------------------------------------------------------ quitarlo y renovar


def test_quitarlo_pide_la_contrasena_y_un_codigo_y_avisa():
    with harness() as h:
        _enter(h)
        secret, codes = activate(h)
        code = code_now(h, secret)
        _problem(confirm(h, "disable", code, "no-es-esta"), 422, "contrasena-actual-incorrecta")
        _problem(confirm(h, "disable", _wrong(code)), 422, "segundo-factor-incorrecto")
        assert h.deliver_emails() == []

        assert confirm(h, "disable", codes[0]).status_code == 204

        [notice] = h.deliver_emails()
        assert notice.kind is AccountEmailKind.SECOND_FACTOR_REMOVED
        assert h.client.get(STATUS).json() == {"active": False, "recovery_codes_left": 0}
        assert password_step(h, EMAIL).status_code == 204


def test_quitarlo_anula_la_entrada_a_medias_de_otro_dispositivo():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h, harness(uow_factory=factory) as other:
        _enter(h)
        secret, codes = activate(h)
        password_step(other, EMAIL)
        assert confirm(h, "disable", code_now(h, secret)).status_code == 204
        _problem(code_step(other, codes[0]), 401, "segundo-factor-caducado")


def test_los_codigos_nuevos_anulan_los_anteriores():
    with harness() as h:
        _enter(h)
        secret, old = activate(h)
        renewed = confirm(h, "recovery-codes", code_now(h, secret))
        assert renewed.status_code == 200
        new = renewed.json()["recovery_codes"]
        assert len(set(new)) == 10
        assert not set(new) & set(old)
        password_step(h, EMAIL)
        _problem(code_step(h, old[0]), 422, "segundo-factor-incorrecto")
        assert code_step(h, new[0]).json() == {"recovery_codes_left": 9}


@pytest.mark.owasp("A04")
@pytest.mark.req("RNF-01")
def test_ni_el_secreto_ni_los_codigos_se_guardan_en_claro_ni_van_al_log(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        secret, codes = _with_second_factor(h)
        password_step(h, EMAIL)
        token = h.client.cookies.get(LOGIN_COOKIE)
        code_step(h, codes[0])

    [factor] = factory.state.second_factors.values()
    stored = repr(factory.state) + repr(factor.encrypted_secret) + repr(factor.recovery_code_hashes)
    for text in (stored, captured_logs.getvalue()):
        for private in (secret, token, *codes, *(code.replace("-", "") for code in codes)):
            assert private not in text
