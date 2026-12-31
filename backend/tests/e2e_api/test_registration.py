"""Registro con verificación de email (RF-AC-01) y registro cerrado (RN-13)."""

from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.ports.platform import AllowedEmail
from kapataz.application.ports.security import PasswordHasherBusyError
from kapataz.domain.platform.settings import PlatformSettings
from kapataz.infrastructure.persistence.tables import PlatformSettingsRow
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import START, STRONG_PASSWORD, fast_hasher, harness


def _closed_registration(*allowed: str) -> MemoryUnitOfWorkFactory:
    """RN-13: cerrado, salvo para los emails habilitados en la zona (RF-SA-07)."""
    factory = MemoryUnitOfWorkFactory()
    factory.set_platform(registration_open=False)
    for email in allowed:
        row = AllowedEmail(uuid4(), email, START)
        factory.state.allowed_emails[row.id] = row
    return factory


def _register(h, email: str, password: str = STRONG_PASSWORD):
    return h.post("/api/auth/register", {"email": email, "password": password})


@pytest.mark.req("RN-13")
@pytest.mark.owasp("A07")
def test_registro_cerrado_responde_igual_al_no_habilitado_y_no_le_envia_nada():
    """F-03: la respuesta no dice qué emails están en la lista."""
    factory = _closed_registration("luis@example.com")
    with harness(uow_factory=factory) as h:
        unlisted = _register(h, "ana@example.com")
        listed = _register(h, "luis@example.com")
        sent = h.deliver_emails()

    assert unlisted.status_code == listed.status_code == 202
    assert unlisted.content == listed.content == b""
    assert [str(email.to) for email in sent] == ["luis@example.com"]
    # Del que no está en la lista no queda ni el email ni la contraseña.
    first, _ = [request for request, _ in factory.state.verifications.values()]
    assert (first.email, first.password_hash) == (None, None)


@pytest.mark.req("RN-13")
@pytest.mark.parametrize("is_open", [True, False])
def test_la_pagina_de_registro_sabe_si_esta_abierto(is_open):
    factory = _closed_registration("ana@example.com")
    factory.set_platform(registration_open=is_open)
    with harness(uow_factory=factory) as h:
        response = h.client.get("/api/auth/registration")

    assert response.status_code == 200
    # Ni la lista ni cuántos hay en ella.
    assert response.json() == {"open": is_open}


@pytest.mark.req("RN-13")
def test_registro_cerrado_admite_email_de_la_lista():
    with harness(uow_factory=_closed_registration("otro@example.com", "ana@example.com")) as h:
        response = _register(h, "  ana@EXAMPLE.com ")
        sent_emails = h.deliver_emails()

    assert response.status_code == 202
    assert [str(sent.to) for sent in sent_emails] == ["ana@example.com"]


def _close(factory: MemoryUnitOfWorkFactory) -> None:
    factory.set_platform(registration_open=False)


def _disallow(factory: MemoryUnitOfWorkFactory) -> None:
    factory.state.allowed_emails.clear()


@pytest.mark.req("RN-13")
@pytest.mark.req("RF-SA-07")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    ("is_open", "allowed", "stop"),
    [(True, (), _close), (False, ("ana@example.com",), _disallow)],
    ids=["registro-cerrado", "email-no-habilitado"],
)
def test_un_alta_pedida_antes_de_cerrar_el_registro_no_crea_la_cuenta(is_open, allowed, stop):
    """S20-01: ni el enlace ya enviado ni el que sigue en la cola."""
    factory = _closed_registration(*allowed)
    factory.set_platform(registration_open=is_open)
    with harness(uow_factory=factory) as h:
        _register(h, "ana@example.com")
        token = h.last_verification_token()
        _register(h, "ana@example.com")
        stop(factory)

        assert h.deliver_emails() == []
        response = h.verify_email(token)

    assert response.status_code == 400
    assert response.json()["type"].endswith("enlace-no-valido")
    assert factory.state.users == {}


@pytest.mark.req("RN-13")
def test_registro_cerrado_por_defecto():
    assert PlatformSettings().registration_open is False
    assert PlatformSettingsRow.__table__.c.registration_open.server_default.arg.text == "false"


@pytest.mark.req("RF-AC-01")
def test_registro_abierto_envia_enlace_de_verificacion():
    with harness() as h:
        response = _register(h, "ana@example.com")
        # La petición no espera al SMTP (F-03): sale después, por la cola.
        assert h.email.sent == []
        [sent] = h.deliver_emails()

    assert response.status_code == 202
    assert response.content == b""
    assert sent.url.startswith("https://kapataz.test/verificar-email?token=")


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_email_ya_registrado_responde_igual_y_no_crea_otra_cuenta():
    with harness() as h:
        h.register_and_verify("ana@example.com")
        response = _register(h, "ANA@example.com", "otra-contrasena-cualquiera")

        assert response.status_code == 202
        assert response.content == b""
        # Cuenta ya verificada: no se manda nada nuevo ni cambia la contraseña.
        assert h.deliver_emails() == []
        assert h.log_in("ana@example.com").status_code == 204


@pytest.mark.req("RF-AC-01")
def test_registro_repetido_sin_verificar_envia_enlace_nuevo():
    with harness() as h:
        _register(h, "ana@example.com")
        first = h.last_verification_token()
        _register(h, "ana@example.com")
        second = h.last_verification_token()

    assert first != second


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_contrasena_corta_se_rechaza():
    with harness() as h:
        response = _register(h, "ana@example.com", "corta-11car")

    assert response.status_code == 422
    assert response.json()["type"] == "/problemas/contrasena-debil"


@pytest.mark.req("RF-AC-01")
def test_email_no_valido_se_rechaza():
    with harness() as h:
        response = _register(h, "no-es-un-email")

    assert response.status_code == 422
    assert response.json()["type"] == "/problemas/email-no-valido"


@pytest.mark.req("RF-AC-01")
def test_errores_de_validacion_no_devuelven_lo_enviado():
    with harness() as h:
        response = h.post("/api/auth/register", {"email": "ana@example.com", "password": 7})

    assert response.status_code == 422
    body = response.json()
    assert body["type"] == "/problemas/datos-no-validos"
    assert all("input" not in error for error in body["errors"])


@pytest.mark.req("RF-AC-01")
def test_verificacion_activa_la_cuenta_y_el_enlace_es_de_un_solo_uso():
    with harness() as h:
        _register(h, "ana@example.com")
        token = h.last_verification_token()
        assert h.log_in("ana@example.com").status_code == 401

        first = h.verify_email(token)
        second = h.verify_email(token)

        assert first.status_code == 204
        assert second.status_code == 400
        assert second.json()["type"] == "/problemas/enlace-no-valido"
        assert h.log_in("ana@example.com").status_code == 204


ATTACKER_PASSWORD = "contrasena-que-puso-otra-persona"


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_secuestro_previo_la_cuenta_se_queda_con_la_contrasena_de_quien_verifica():
    """F-02: alguien registra antes el email de otra persona con su contraseña."""
    with harness() as h:
        _register(h, "ana@example.com", ATTACKER_PASSWORD)
        first_link = h.last_verification_token()
        _register(h, "ana@example.com", STRONG_PASSWORD)
        own_link = h.last_verification_token()

        assert h.verify_email(own_link).status_code == 204
        assert h.log_in("ana@example.com", ATTACKER_PASSWORD).status_code == 401
        assert h.log_in("ana@example.com").status_code == 204

        # El enlace del primer registro ya no sirve ni cambia la contraseña.
        stale = h.verify_email(first_link, ATTACKER_PASSWORD)
        assert stale.status_code == 400
        assert stale.json()["type"] == "/problemas/enlace-no-valido"
        assert h.log_in("ana@example.com", ATTACKER_PASSWORD).status_code == 401
        assert h.log_in("ana@example.com").status_code == 204


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_abrir_el_enlace_de_un_registro_ajeno_no_activa_la_cuenta():
    """F-02: la víctima abre el enlace que pidió el atacante y escribe su propia contraseña."""
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        _register(h, "ana@example.com", ATTACKER_PASSWORD)
        link = h.last_verification_token()
        wrong = h.verify_email(link, STRONG_PASSWORD)

        assert wrong.status_code == 422
        assert wrong.json()["type"] == "/problemas/contrasena-del-registro-incorrecta"
        assert factory.state.users == {}
        assert h.log_in("ana@example.com", ATTACKER_PASSWORD).status_code == 401
        # Equivocarse no gasta el enlace.
        assert h.verify_email(link, ATTACKER_PASSWORD).status_code == 204


@pytest.mark.req("RF-AC-01")
def test_la_cuenta_nace_al_verificar():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        _register(h, "ana@example.com")
        token = h.last_verification_token()
        assert (factory.state.users, factory.state.tenants) == ({}, {})
        assert h.verify_email(token).status_code == 204

    assert [user.email for user in factory.state.users.values()] == ["ana@example.com"]


class BusyHasher:
    """Como Argon2PasswordHasher sin sitio para otro cálculo (F-04)."""

    async def hash(self, plain: str) -> str:
        raise PasswordHasherBusyError

    async def verify(self, password_hash: str, plain: str) -> bool:
        raise PasswordHasherBusyError


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
@pytest.mark.parametrize("path", ["/api/auth/register", "/api/auth/login"])
def test_sin_sitio_para_calcular_la_contrasena_responde_429_con_retry_after(path):
    with harness(hasher=BusyHasher()) as h:
        response = h.post(path, {"email": "ana@example.com", "password": STRONG_PASSWORD})

    assert response.status_code == 429
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["retry-after"] == "2"
    assert response.json() == {
        "type": "/problemas/demasiadas-peticiones",
        "title": "Demasiadas peticiones. Espera un poco.",
        "status": 429,
    }


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_el_429_por_falta_de_sitio_no_revela_si_el_email_tiene_cuenta():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        h.register_and_verify("ana@example.com")
    with harness(uow_factory=factory, hasher=BusyHasher()) as h:
        existing = h.log_in("ana@example.com")
        unknown = h.log_in("nadie@example.com")

    assert existing.status_code == unknown.status_code == 429
    assert existing.json() == unknown.json()


@pytest.mark.req("RF-AC-01")
def test_con_sitio_el_registro_sigue_igual():
    with harness(hasher=fast_hasher()) as h:
        assert _register(h, "ana@example.com").status_code == 202


@pytest.mark.req("RF-AC-01")
def test_enlace_caducado_no_verifica():
    with harness() as h:
        _register(h, "ana@example.com")
        token = h.last_verification_token()
        h.clock.advance(timedelta(hours=24, seconds=1))
        response = h.verify_email(token)

    assert response.status_code == 400
    assert response.json()["type"] == "/problemas/enlace-no-valido"


@pytest.mark.req("RF-AC-01")
def test_enlace_inventado_no_verifica():
    with harness() as h:
        response = h.verify_email("inventado")

    assert response.status_code == 400


# Un email válido de 250 caracteres: antes se copiaba en tenants.name, de 200 (F-05).
LONG_EMAIL = "a" * 64 + "@" + ("b" * 60 + ".") * 3 + "es"


@pytest.mark.req("RF-AC-01")
@pytest.mark.req("RNF-01")
def test_la_cuenta_no_copia_el_email_en_su_nombre():
    factory = MemoryUnitOfWorkFactory()
    with harness(uow_factory=factory) as h:
        h.register_and_verify(LONG_EMAIL)

    [tenant] = factory.state.tenants.values()
    assert tenant.name is None
