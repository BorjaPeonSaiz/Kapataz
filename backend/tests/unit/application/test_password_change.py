"""Cambiar la contraseña revoca todas las sesiones del usuario (ADR-025) y F-02."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.use_cases.password_change import replace_password
from kapataz.application.use_cases.verify_email import VerifyEmail
from kapataz.domain.accounts.errors import InvalidVerificationLinkError
from kapataz.domain.accounts.model import (
    EMAIL_VERIFICATION_TTL,
    SESSION_TTL,
    EmailVerification,
    Session,
    SessionId,
    Tenant,
    TenantId,
    TenantKind,
    User,
    UserId,
)
from kapataz.domain.accounts.tokens import hash_token
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.security.throttle_keys import HmacThrottleKeys
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import fast_hasher

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.owasp("A07")]

HASHER = fast_hasher()
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)


def _add_user(factory: MemoryUnitOfWorkFactory, *, verified: bool) -> UserId:
    tenant_id = TenantId(uuid4())
    user_id = UserId(uuid4())
    state = factory.state
    state.tenants[tenant_id] = Tenant(tenant_id, None, TenantKind.STANDARD, None, NOW)
    state.users[user_id] = User(
        id=user_id,
        tenant_id=tenant_id,
        email=f"{user_id.hex[:8]}@example.com",
        password_hash="hash-antiguo",
        email_verified_at=NOW if verified else None,
        created_at=NOW,
    )
    return user_id


def _add_session(factory: MemoryUnitOfWorkFactory, user_id: UserId) -> SessionId:
    session_id = SessionId(uuid4())
    factory.state.sessions[session_id] = (
        Session(session_id, user_id, NOW, NOW, NOW + SESSION_TTL, None),
        uuid4().hex,
    )
    return session_id


def _add_link(factory: MemoryUnitOfWorkFactory, user_id: UserId, token: str, password: str) -> str:
    password_hash = asyncio.run(HASHER.hash(password))
    verification = EmailVerification(
        id=uuid4(),
        email=factory.state.users[user_id].email,
        expires_at=NOW + EMAIL_VERIFICATION_TTL,
        used_at=None,
        password_hash=password_hash,
    )
    factory.state.verifications[verification.id] = (verification, hash_token(token))
    return password_hash


def _verify(factory: MemoryUnitOfWorkFactory, token: str, password: str) -> None:
    clock = FrozenClock(NOW)
    throttle = AuthThrottle(factory, HmacThrottleKeys("secreto-de-pruebas"), clock)
    use_case = VerifyEmail(factory, HASHER, throttle, clock)
    asyncio.run(use_case.execute(token, password, ip="203.0.113.7"))


def test_cambiar_la_contrasena_revoca_todas_las_sesiones_del_usuario_y_solo_las_suyas():
    factory = MemoryUnitOfWorkFactory()
    user = _add_user(factory, verified=True)
    other = _add_user(factory, verified=True)
    mine = [_add_session(factory, user) for _ in range(3)]
    theirs = _add_session(factory, other)
    later = NOW + timedelta(minutes=1)

    async def change() -> None:
        async with factory() as uow:
            await replace_password(uow, user, "hash-nuevo", now=later)
            await uow.commit()

    asyncio.run(change())

    state = factory.state
    assert state.users[user].password_hash == "hash-nuevo"
    assert all(state.sessions[s][0].revoked_at == later for s in mine)
    assert state.sessions[theirs][0].revoked_at is None
    assert state.users[other].password_hash == "hash-antiguo"


def test_verificar_aplica_la_contrasena_del_enlace_y_descarta_los_demas():
    """F-02, con un usuario sin verificar de antes de la migración 0034."""
    factory = MemoryUnitOfWorkFactory()
    user = _add_user(factory, verified=False)
    _add_link(factory, user, "enlace-del-atacante", "contrasena-del-atacante")
    own_hash = _add_link(factory, user, "enlace-de-la-duena", "contrasena-de-la-duena")
    stray = _add_session(factory, user)

    _verify(factory, "enlace-de-la-duena", "contrasena-de-la-duena")

    state = factory.state
    assert state.users[user].password_hash == own_hash
    assert state.users[user].email_verified_at == NOW
    assert state.sessions[stray][0].revoked_at == NOW
    # Ningún enlace guarda ya una contraseña, y el otro ya no sirve.
    links = [v for v, _ in state.verifications.values()]
    assert all(v.password_hash is None and v.used_at == NOW for v in links)
    with pytest.raises(InvalidVerificationLinkError):
        _verify(factory, "enlace-del-atacante", "contrasena-del-atacante")
    assert state.users[user].password_hash == own_hash


def test_un_enlace_pendiente_de_una_cuenta_ya_verificada_no_cambia_la_contrasena():
    """Un registro que se cruza con la verificación deja un enlace que ya no vale."""
    factory = MemoryUnitOfWorkFactory()
    user = _add_user(factory, verified=True)
    _add_link(factory, user, "enlace-tardio", "contrasena-tardia")

    with pytest.raises(InvalidVerificationLinkError):
        _verify(factory, "enlace-tardio", "contrasena-tardia")

    assert factory.state.users[user].password_hash == "hash-antiguo"
