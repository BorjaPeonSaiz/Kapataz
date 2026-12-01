"""Registro con verificación de email (RF-AC-01) y registro cerrado (RN-13)."""

from datetime import timedelta

import pytest

from kapataz.application.ports.security import PasswordHasherBusyError
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import STRONG_PASSWORD, fast_hasher, harness, make_settings


def _register(h, email: str, password: str = STRONG_PASSWORD):
    return h.post("/api/auth/register", {"email": email, "password": password})


@pytest.mark.req("RN-13")
def test_registro_cerrado_rechaza_email_no_habilitado():
    with harness(make_settings(registration_open=False)) as h:
        response = _register(h, "ana@example.com")

    assert response.status_code == 403
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == "/problemas/registro-cerrado"
    assert h.email.sent == []


@pytest.mark.req("RN-13")
def test_registro_cerrado_admite_email_de_la_lista():
    settings = make_settings(
        registration_open=False, registration_allowlist="otro@example.com, Ana@Example.com"
    )
    with harness(settings) as h:
        response = _register(h, "  ana@EXAMPLE.com ")

    assert response.status_code == 202
    assert [str(sent.to) for sent in h.email.sent] == ["ana@example.com"]


@pytest.mark.req("RN-13")
def test_registro_cerrado_por_defecto():
    settings = make_settings()
    defaults = type(settings).model_fields["registration_open"].default
    assert defaults is False


@pytest.mark.req("RF-AC-01")
def test_registro_abierto_envia_enlace_de_verificacion():
    with harness(make_settings(registration_open=True)) as h:
        response = _register(h, "ana@example.com")

    assert response.status_code == 202
    assert response.content == b""
    [sent] = h.email.sent
    assert sent.verification_url.startswith("https://kapataz.test/verificar-email?token=")


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_email_ya_registrado_responde_igual_y_no_crea_otra_cuenta():
    with harness() as h:
        h.register_and_verify("ana@example.com")
        sent_before = len(h.email.sent)
        response = _register(h, "ANA@example.com", "otra-contrasena-cualquiera")

        assert response.status_code == 202
        assert response.content == b""
        # Cuenta ya verificada: no se manda nada nuevo ni cambia la contraseña.
        assert len(h.email.sent) == sent_before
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

        first = h.post("/api/auth/verify-email", {"token": token})
        second = h.post("/api/auth/verify-email", {"token": token})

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

        assert h.post("/api/auth/verify-email", {"token": own_link}).status_code == 204
        assert h.log_in("ana@example.com", ATTACKER_PASSWORD).status_code == 401
        assert h.log_in("ana@example.com").status_code == 204

        # El enlace del primer registro ya no sirve ni cambia la contraseña.
        stale = h.post("/api/auth/verify-email", {"token": first_link})
        assert stale.status_code == 400
        assert stale.json()["type"] == "/problemas/enlace-no-valido"
        assert h.log_in("ana@example.com", ATTACKER_PASSWORD).status_code == 401
        assert h.log_in("ana@example.com").status_code == 204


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
        h.clock.advance(timedelta(hours=24, seconds=1))
        response = h.post("/api/auth/verify-email", {"token": h.last_verification_token()})

    assert response.status_code == 400
    assert response.json()["type"] == "/problemas/enlace-no-valido"


@pytest.mark.req("RF-AC-01")
def test_enlace_inventado_no_verifica():
    with harness() as h:
        response = h.post("/api/auth/verify-email", {"token": "inventado"})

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
