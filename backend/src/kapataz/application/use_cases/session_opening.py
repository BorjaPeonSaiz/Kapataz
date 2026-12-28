"""Apertura de una sesión, común al inicio de sesión y al cambio de contraseña (ADR-025)."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.accounts.model import SESSION_TTL, AccountSpace, Session, SessionId, UserId
from kapataz.domain.accounts.tokens import hash_token, new_secret_token


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """El token en claro solo sale de aquí hacia la cookie ``HttpOnly``."""

    # Con el token se entra en la cuenta: no sale en el repr.
    token: str = field(repr=False)
    expires_at: datetime


async def open_session(
    uow: UnitOfWork, user_id: UserId, *, now: datetime, space: AccountSpace = AccountSpace.OWN
) -> IssuedSession:
    """Crea la sesión en la unidad de trabajo, sin confirmar."""
    token = new_secret_token()
    session = Session(
        id=SessionId(uuid4()),
        user_id=user_id,
        created_at=now,
        last_seen_at=now,
        expires_at=now + SESSION_TTL,
        revoked_at=None,
        space=space,
    )
    await uow.accounts.add_session(session, hash_token(token))
    return IssuedSession(token=token, expires_at=session.expires_at)
