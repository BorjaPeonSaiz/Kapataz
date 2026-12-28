"""Límite de intentos y de peticiones de email por la API (RF-AC-01, ADR-025, T-07, T-09)."""

from datetime import timedelta

import pytest

from kapataz.api.cookies import DEVICE_COOKIE
from kapataz.application.ports.security import PasswordHasherBusyError
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import STRONG_PASSWORD, fast_hasher, harness, set_cookie_headers

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.owasp("A07")]

EMAIL = "ana@example.com"
WRONG = "contrasena-equivocada"
IP = "203.0.113.7"
OTHER_IP = "203.0.113.200"


class CountingHasher:
    """Argon2 de pruebas que cuenta los cálculos y puede quedarse sin sitio (F-04)."""

    def __init__(self) -> None:
        self._real = fast_hasher()
        self.calls = 0
        self.busy = False

    async def hash(self, password: str) -> str:
        return await self._real.hash(self._count(password))

    async def verify(self, password_hash: str, password: str) -> bool:
        return await self._real.verify(password_hash, self._count(password))

    def _count(self, password: str) -> str:
        if self.busy:
            raise PasswordHasherBusyError("sin sitio")
        self.calls += 1
        return password


def _login(h, email: str = EMAIL, password: str = WRONG):
    return h.post("/api/auth/login", {"email": email, "password": password})


def _fail(h, times: int, email: str = EMAIL) -> None:
    for _ in range(times):
        assert _login(h, email).status_code == 401


def _blocked(response) -> int:
    """Que la respuesta es la del bloqueo, y los segundos de espera que dice."""
    assert response.status_code == 429, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "/problemas/demasiados-intentos",
        "title": "Demasiados intentos. Espera un poco y vuelve a probar.",
        "status": 429,
    }
    return int(response.headers["retry-after"])


@pytest.mark.parametrize("email", [EMAIL, "nadie@example.com", "no-es-un-email"])
def test_a07_bloqueo_creciente(email):
    """Exista o no la cuenta: mismas respuestas, mismas esperas y sin calcular Argon2."""
    hasher = CountingHasher()
    with harness(hasher=hasher) as h:
        h.register_and_verify(EMAIL)
        _fail(h, 5, email)
        for minutes in (1, 2, 4, 8, 15, 15):
            before = hasher.calls
            assert _blocked(_login(h, email)) == minutes * 60
            # Bloqueado tampoco vale la buena, y no se calcula nada (F-04).
            assert _blocked(_login(h, email, STRONG_PASSWORD)) == minutes * 60
            assert hasher.calls == before
            h.clock.advance(timedelta(minutes=minutes))
            _fail(h, 1, email)


def test_pasada_la_espera_la_contrasena_buena_entra_y_pone_el_contador_a_cero():
    with harness() as h:
        h.register_and_verify(EMAIL)
        _fail(h, 5)
        h.clock.advance(timedelta(minutes=1))
        assert _login(h, password=STRONG_PASSWORD).status_code == 204

        # Otra vez cinco fallos antes de esperar, y de nuevo un minuto.
        _fail(h, 5)
        assert _blocked(_login(h)) == 60


def test_fallar_desde_una_ip_no_deja_fuera_a_quien_entra_desde_otra():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory, client_ip=IP) as attacker:
        attacker.register_and_verify(EMAIL)
        _fail(attacker, 5)
        _blocked(_login(attacker))
        with harness(uow_factory=factory, client_ip=OTHER_IP) as owner:
            assert _login(owner, password=STRONG_PASSWORD).status_code == 204
            # Lo que haga la dueña no le quita la espera al otro.
            _blocked(_login(attacker))


def test_por_email_se_bloquea_a_los_veinte_fallos_vengan_de_donde_vengan():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory, client_ip=IP) as owner:
        owner.register_and_verify(EMAIL)
        assert owner.log_in(EMAIL).status_code == 204
        # Con otro navegador en la misma IP: el suyo ya es conocido (S10-32).
        owner.client.cookies.delete(DEVICE_COOKIE)
        _fail_from_everywhere(factory)
        assert _blocked(_login(owner, password=STRONG_PASSWORD)) == 15 * 60
        # Las sesiones ya abiertas siguen, y otro email también.
        assert owner.client.get("/api/auth/me").status_code == 200
        assert _login(owner, "luis@example.com").status_code == 401


def _fail_from_everywhere(factory) -> None:
    """Veinte fallos con ese email, desde cinco sitios."""
    for host in range(5):
        with harness(uow_factory=factory, client_ip=f"198.51.100.{host}") as h:
            _fail(h, 4)


def test_en_un_dispositivo_que_ya_entro_no_cuentan_los_fallos_de_otros():
    """S10-32: nadie deja fuera a la dueña de su propio navegador, ni con la sesión cerrada."""
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory, client_ip=IP) as owner:
        owner.register_and_verify(EMAIL)
        response = _login(owner, password=STRONG_PASSWORD)
        [cookie] = set_cookie_headers(response, DEVICE_COOKIE)
        assert "HttpOnly" in cookie
        assert "Secure" in cookie
        assert f"Max-Age={90 * 24 * 3600}" in cookie
        assert EMAIL not in cookie
        assert owner.post("/api/auth/logout").status_code == 204

        _fail_from_everywhere(factory)

        assert _login(owner, password=STRONG_PASSWORD).status_code == 204
        # Y puede cambiar la contraseña mientras dura el ataque.
        change = {"current_password": STRONG_PASSWORD, "new_password": "otra-bien-larga-de-ana"}
        assert owner.put("/api/auth/password", change).status_code == 204
        # Este navegador sigue siendo conocido con la nueva.
        assert owner.post("/api/auth/logout").status_code == 204
        assert _login(owner, password=change["new_password"]).status_code == 204


def test_al_cambiar_la_contrasena_dejan_de_valer_las_cookies_de_los_demas_dispositivos():
    """Quien supo la anterior no se guarda unas cuantas para seguir probando."""
    factory = MemoryUnitOfWorkFactory()
    with (
        harness(uow_factory=factory, client_ip=IP) as owner,
        harness(uow_factory=factory, client_ip=OTHER_IP) as thief,
    ):
        owner.register_and_verify(EMAIL)
        _login(owner, password=STRONG_PASSWORD)
        _login(thief, password=STRONG_PASSWORD)
        assert thief.client.cookies.get(DEVICE_COOKIE)
        change = {"current_password": STRONG_PASSWORD, "new_password": "otra-bien-larga-de-ana"}
        assert owner.put("/api/auth/password", change).status_code == 204

        _fail_from_everywhere(factory)

        _blocked(_login(thief, password=STRONG_PASSWORD))


def test_en_un_dispositivo_conocido_sus_fallos_cuentan_aparte():
    """Con la cookie robada hay los mismos intentos que en un dispositivo, no los que se quiera."""
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory, client_ip=IP) as owner:
        owner.register_and_verify(EMAIL)
        _login(owner, password=STRONG_PASSWORD)
        token = owner.client.cookies.get(DEVICE_COOKIE)
        assert token is not None
        for host in range(5):
            with harness(uow_factory=factory, client_ip=f"198.51.100.{host}") as thief:
                thief.client.cookies.set(DEVICE_COOKIE, token)
                _fail(thief, 4)
        with harness(uow_factory=factory, client_ip=OTHER_IP) as thief:
            thief.client.cookies.set(DEVICE_COOKIE, token)
            assert _blocked(_login(thief)) == 15 * 60
        # Los demás dispositivos no lo notan.
        with harness(uow_factory=factory, client_ip="203.0.113.201") as elsewhere:
            assert _login(elsewhere, password=STRONG_PASSWORD).status_code == 204


@pytest.mark.parametrize("fake", ["otra-cuenta", "caducada", "retocada", "basura"])
def test_una_cookie_de_dispositivo_que_no_vale_no_salta_el_limite(fake):
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory, client_ip=IP) as h:
        other = "luis@example.com" if fake == "otra-cuenta" else EMAIL
        for email in {EMAIL, other}:
            h.register_and_verify(email)
        _login(h, other, STRONG_PASSWORD)
        token = h.client.cookies.get(DEVICE_COOKIE)
        assert token is not None
        nonce, expires, signature = token.split(".")
        tokens = {
            "retocada": f"{nonce}.{int(expires) + 1}.{signature}",
            "basura": "..",
        }
        _fail_from_everywhere(factory)
        with harness(uow_factory=factory, client_ip=OTHER_IP) as attacker:
            if fake == "caducada":
                # Los fallos, otra vez, cuando la cookie ya ha caducado.
                attacker.clock.advance(timedelta(days=90))
                for host in range(5):
                    with harness(uow_factory=factory, client_ip=f"192.0.2.{host}") as late:
                        late.clock.advance(timedelta(days=90))
                        _fail(late, 4)
            attacker.client.cookies.set(DEVICE_COOKIE, tokens.get(fake, token))
            _blocked(_login(attacker, password=STRONG_PASSWORD))


def test_por_ip_se_bloquea_a_los_treinta_fallos_con_cualquier_email():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory, client_ip=IP) as h:
        h.register_and_verify(EMAIL)
        for number in range(30):
            _fail(h, 1, f"persona{number}@example.com")
        assert _blocked(_login(h, password=STRONG_PASSWORD)) == 15 * 60
        with harness(uow_factory=factory, client_ip=OTHER_IP) as elsewhere:
            assert _login(elsewhere, password=STRONG_PASSWORD).status_code == 204


def test_entrar_bien_no_borra_los_fallos_por_ip():
    """Con una cuenta propia no se compran intentos contra las demás."""
    with harness() as h:
        h.register_and_verify(EMAIL)
        for number in range(29):
            _fail(h, 1, f"persona{number}@example.com")
        assert _login(h, password=STRONG_PASSWORD).status_code == 204
        _fail(h, 1, "otra@example.com")
        assert _blocked(_login(h, password=STRONG_PASSWORD)) == 15 * 60


def test_sin_sitio_para_calcular_no_cuenta_como_fallo():
    hasher = CountingHasher()
    with harness(hasher=hasher) as h:
        h.register_and_verify(EMAIL)
        hasher.busy = True
        for _ in range(8):
            response = _login(h, password=STRONG_PASSWORD)
            assert response.status_code == 429
            assert response.json()["type"] != "/problemas/demasiados-intentos"
        hasher.busy = False
        assert _login(h, password=STRONG_PASSWORD).status_code == 204


@pytest.mark.req("RF-AC-01")
def test_probar_contrasenas_con_el_enlace_de_un_registro_tambien_se_cuenta():
    with harness() as h:
        h.post("/api/auth/register", {"email": EMAIL, "password": STRONG_PASSWORD})
        token = h.last_verification_token()
        for _ in range(5):
            assert h.verify_email(token, WRONG).status_code == 422
        assert _blocked(h.verify_email(token)) == 60
        h.clock.advance(timedelta(minutes=1))
        assert h.verify_email(token).status_code == 204


@pytest.mark.req("RF-AC-03")
def test_recuperar_la_contrasena_pone_a_cero_los_contadores_de_ese_email():
    with harness() as h:
        h.register_and_verify(EMAIL)
        _fail(h, 5)
        _blocked(_login(h, password=STRONG_PASSWORD))
        h.post("/api/auth/request-password-reset", {"email": EMAIL})
        new = "otra-contrasena-bien-larga"
        body = {"token": h.last_reset_token(), "new_password": new}
        assert h.post("/api/auth/reset-password", body).status_code == 204
        assert _login(h, password=new).status_code == 204


@pytest.mark.req("RF-AC-01")
@pytest.mark.req("RF-AC-03")
@pytest.mark.owasp("LLM10")
def test_por_ip_diez_peticiones_de_email_por_hora_entre_registro_y_recuperacion():
    hasher = CountingHasher()
    with harness(hasher=hasher) as h:
        for number in range(5):
            email = f"persona{number}@example.com"
            assert (
                h.post(
                    "/api/auth/register", {"email": email, "password": STRONG_PASSWORD}
                ).status_code
                == 202
            )
            assert h.post("/api/auth/request-password-reset", {"email": email}).status_code == 202
        calls = hasher.calls
        register = h.post("/api/auth/register", {"email": EMAIL, "password": STRONG_PASSWORD})
        reset = h.post("/api/auth/request-password-reset", {"email": EMAIL})

        assert (_blocked(register), _blocked(reset)) == (3600, 3600)
        assert hasher.calls == calls
        h.clock.advance(timedelta(hours=1))
        assert h.post("/api/auth/request-password-reset", {"email": EMAIL}).status_code == 202


@pytest.mark.req("RF-AC-03")
def test_por_email_a_la_cuarta_peticion_responde_igual_y_no_envia_nada():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        h.register_and_verify(EMAIL)
        answers = [h.post("/api/auth/request-password-reset", {"email": EMAIL}) for _ in range(4)]
        sent = h.deliver_emails()

    assert [(a.status_code, a.content) for a in answers] == [(202, b"")] * 4
    assert len(sent) == 3
    # De la que se pasa no queda a quién iba.
    assert [r.user_id is None for r, _ in factory.state.password_resets.values()] == [
        False,
        False,
        False,
        True,
    ]


@pytest.mark.req("RF-AC-03")
def test_registrar_un_email_ajeno_no_gasta_los_enlaces_de_recuperacion_de_su_duena():
    with harness() as h:
        h.register_and_verify(EMAIL)
        h.deliver_emails()
        for _ in range(3):
            body = {"email": EMAIL, "password": "la-de-quien-molesta"}
            assert h.post("/api/auth/register", body).status_code == 202
        assert h.deliver_emails() == []
        h.post("/api/auth/request-password-reset", {"email": EMAIL})
        assert len(h.deliver_emails()) == 1


@pytest.mark.req("RF-AC-01")
def test_un_registro_sin_sitio_para_calcular_no_gasta_las_peticiones_de_email():
    hasher = CountingHasher()
    with harness(hasher=hasher) as h:
        body = {"email": EMAIL, "password": STRONG_PASSWORD}
        hasher.busy = True
        for _ in range(12):
            response = h.post("/api/auth/register", body)
            assert response.status_code == 429
            assert response.json()["type"] != "/problemas/demasiados-intentos"
        hasher.busy = False
        assert h.post("/api/auth/register", body).status_code == 202
        assert len(h.deliver_emails()) == 1


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("A09")
def test_ni_los_contadores_ni_el_log_guardan_el_email_o_la_ip(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory, client_ip=IP) as h:
        _fail(h, 5)
        _blocked(_login(h))

    stored = repr(factory.state.auth_throttles)
    assert factory.state.auth_throttles
    logs = captured_logs.getvalue()
    assert "demasiados_intentos" in logs
    for text in (stored, logs):
        assert EMAIL not in text
        assert IP not in text
