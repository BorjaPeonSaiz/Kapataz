"""Reglas de cuentas en el dominio, sin E/S."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import (
    InvalidDemoParentError,
    InvalidEmailError,
    WeakPasswordError,
)
from kapataz.domain.accounts.model import (
    SESSION_TOUCH_INTERVAL,
    EmailVerification,
    PasswordReset,
    Session,
    SessionId,
    Tenant,
    TenantId,
    TenantKind,
    UserId,
    demo_tenant_id,
)
from kapataz.domain.accounts.password_policy import check_password_policy
from kapataz.domain.accounts.registration_policy import RegistrationPolicy
from kapataz.domain.accounts.tokens import hash_token, new_secret_token

NOW = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)


@pytest.mark.req("RF-AC-01")
@pytest.mark.parametrize("raw", ["Ana@Example.COM", "  ana@example.com\t", "ANA@EXAMPLE.COM"])
def test_email_se_normaliza(raw):
    assert EmailAddress.parse(raw).value == "ana@example.com"


@pytest.mark.req("RF-AC-01")
@pytest.mark.parametrize(
    "raw",
    [
        *("", "ana", "ana@", "@example.com", "ana@example", "a b@c.es"),
        # Sintaxis de cabecera: el correo llegaría a ana@example.com (S10-30).
        *("x<ana@example.com>", "ana@example.com(x)", "ana@example.com,", '"ana"@example.com'),
        *(
            "luis,ana@example.com",
            "luis;ana@example.com",
            "ana@[example.com]",
            "a:ana@example.com;",
        ),
    ],
)
def test_email_no_valido(raw):
    with pytest.raises(InvalidEmailError):
        EmailAddress.parse(raw)


@pytest.mark.req("RF-AC-01")
def test_email_demasiado_largo():
    with pytest.raises(InvalidEmailError):
        EmailAddress.parse("a" * 250 + "@example.com")


@pytest.mark.req("RF-AC-01")
def test_email_sin_normalizar_no_se_puede_construir():
    with pytest.raises(InvalidEmailError):
        EmailAddress("Ana@example.com")


@pytest.mark.req("RF-AC-01")
@given(st.emails())
def test_normalizar_es_idempotente(raw):
    try:
        email = EmailAddress.parse(raw)
    except InvalidEmailError:
        return
    assert EmailAddress.parse(email.value) == email


@pytest.mark.req("RF-AC-01")
@pytest.mark.parametrize("password", ["x" * 11, " " * 12, "x" * 1025, ""])
def test_contrasena_rechazada(password):
    with pytest.raises(WeakPasswordError):
        check_password_policy(password)


@pytest.mark.req("RF-AC-01")
@pytest.mark.parametrize("password", ["x" * 12, "ñ" * 12, "x" * 1024])
def test_contrasena_aceptada(password):
    check_password_policy(password)


@pytest.mark.req("RN-13")
def test_registro_cerrado_por_defecto_sin_lista():
    assert not RegistrationPolicy().allows(EmailAddress.parse("ana@example.com"))


@pytest.mark.req("RN-13")
def test_registro_cerrado_con_lista():
    policy = RegistrationPolicy(
        is_open=False, allowlist=frozenset({EmailAddress.parse("ana@example.com")})
    )
    assert policy.allows(EmailAddress.parse("ANA@example.com"))
    assert not policy.allows(EmailAddress.parse("luis@example.com"))


@pytest.mark.req("RF-AC-01")
def test_registro_abierto():
    assert RegistrationPolicy(is_open=True).allows(EmailAddress.parse("luis@example.com"))


@pytest.mark.req("RF-AC-01")
def test_tokens_aleatorios_y_hash_estable():
    first, second = new_secret_token(), new_secret_token()
    assert first != second
    assert len(first) >= 43
    assert hash_token(first) == hash_token(first)
    assert len(hash_token(first)) == 64
    assert first not in hash_token(first)


def _session(**overrides):
    values: dict[str, Any] = {
        "id": SessionId(uuid4()),
        "user_id": UserId(uuid4()),
        "created_at": NOW,
        "last_seen_at": NOW,
        "expires_at": NOW + timedelta(days=14),
        "revoked_at": None,
    }
    values.update(overrides)
    return Session(**values)


@pytest.mark.req("RF-AC-01")
def test_sesion_activa_caducada_y_revocada():
    assert _session().is_active(NOW)
    assert not _session().is_active(NOW + timedelta(days=14))
    assert not _session(revoked_at=NOW).is_active(NOW)


@pytest.mark.infra(
    "solo limita las escrituras de last_seen_at; RF-AC-02 (ver las sesiones) aún no existe"
)
def test_sesion_solo_se_toca_cada_cierto_tiempo():
    session = _session()
    assert not session.needs_touch(NOW + SESSION_TOUCH_INTERVAL - timedelta(seconds=1))
    assert session.needs_touch(NOW + SESSION_TOUCH_INTERVAL)


@pytest.mark.req("RF-AC-01")
def test_enlace_de_verificacion_de_un_solo_uso_y_con_caducidad():
    verification = EmailVerification(
        id=uuid4(),
        email="ana@example.com",
        expires_at=NOW + timedelta(hours=24),
        used_at=None,
        password_hash="$argon2id$hash-del-registro",
    )
    assert verification.is_usable(NOW)
    assert not verification.is_usable(NOW + timedelta(hours=24))
    used = EmailVerification(
        id=uuid4(),
        email="ana@example.com",
        expires_at=NOW + timedelta(hours=24),
        used_at=NOW,
        password_hash=None,
    )
    assert not used.is_usable(NOW)


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
@pytest.mark.parametrize(
    ("used_at", "password_hash"),
    [(None, None), (NOW, "$argon2id$hash-del-registro")],
    ids=["pendiente-sin-contrasena", "usado-con-contrasena"],
)
def test_enlace_pendiente_lleva_la_contrasena_del_registro_y_el_usado_no(used_at, password_hash):
    """F-02: verificar aplica la contraseña del registro que pidió el enlace."""
    with pytest.raises(ValueError, match="contraseña"):
        EmailVerification(
            id=uuid4(),
            email="ana@example.com",
            expires_at=NOW + timedelta(hours=24),
            used_at=used_at,
            password_hash=password_hash,
        )


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_una_peticion_sin_nada_que_enviar_no_lleva_contrasena():
    """F-03: el email que ya tiene cuenta o no está habilitado no se guarda."""
    expires_at = NOW + timedelta(hours=24)
    EmailVerification(uuid4(), None, expires_at, None, None)
    with pytest.raises(ValueError, match="contraseña"):
        EmailVerification(uuid4(), None, expires_at, None, "$argon2id$hash")


@pytest.mark.req("RF-AC-03")
def test_enlace_de_recuperacion_de_un_solo_uso_y_con_caducidad():
    reset = PasswordReset(uuid4(), UserId(uuid4()), NOW + timedelta(hours=1), None)
    assert reset.is_usable(NOW)
    assert not reset.is_usable(NOW + timedelta(hours=1))
    assert not replace(reset, used_at=NOW).is_usable(NOW)


@pytest.mark.req("RF-CF-04")
def test_espacio_de_demostracion_exige_cuenta_padre():
    parent = TenantId(uuid4())
    Tenant(TenantId(uuid4()), "demo", TenantKind.DEMO, parent, NOW)
    Tenant(TenantId(uuid4()), "normal", TenantKind.STANDARD, None, NOW)
    with pytest.raises(ValueError, match="demostración"):
        Tenant(TenantId(uuid4()), "demo", TenantKind.DEMO, None, NOW)
    with pytest.raises(ValueError, match="demostración"):
        Tenant(TenantId(uuid4()), "normal", TenantKind.STANDARD, parent, NOW)


@pytest.mark.req("RF-CF-04")
def test_el_espacio_de_demostracion_de_una_cuenta_tiene_id_derivado_y_estable():
    parent = Tenant(TenantId(uuid4()), None, TenantKind.STANDARD, None, NOW)
    demo = Tenant.demo_of(parent, NOW)
    assert demo == Tenant(demo_tenant_id(parent.id), None, TenantKind.DEMO, parent.id, NOW)
    # El mismo para la misma cuenta, distinto del de la cuenta y del de otra.
    assert demo_tenant_id(parent.id) == demo.id
    assert demo.id != parent.id
    assert demo_tenant_id(TenantId(uuid4())) != demo.id


@pytest.mark.req("RF-CF-04")
def test_un_espacio_de_demostracion_no_tiene_otro_dentro():
    parent = Tenant(TenantId(uuid4()), None, TenantKind.STANDARD, None, NOW)
    demo = Tenant.demo_of(parent, NOW)
    with pytest.raises(InvalidDemoParentError):
        Tenant.demo_of(demo, NOW)


@pytest.mark.req("RF-CF-04")
def test_el_id_del_espacio_de_demostracion_no_cambia_nunca():
    """I-6: valor fijo. Si cambia el espacio de nombres, los espacios ya creados se pierden."""
    parent = TenantId(UUID("6f1c2a4e-3b5d-4e7f-8a9b-0c1d2e3f4a5b"))
    assert demo_tenant_id(parent) == UUID("02b85faa-6190-5dba-97b7-3fe1e20e4604")
