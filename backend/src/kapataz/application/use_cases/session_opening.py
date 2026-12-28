"""Apertura de una sesión, común a la entrada y al cambio de contraseña (ADR-025)."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.accounts.device import UNKNOWN_DEVICE, Device
from kapataz.domain.accounts.model import SESSION_TTL, AccountSpace, Session, SessionId, UserId
from kapataz.domain.accounts.tokens import hash_token, new_secret_token


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """El token en claro solo sale de aquí hacia la cookie ``HttpOnly``."""

    # Con el token se entra en la cuenta: no sale en el repr.
    token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class LoggedIn:
    """Una entrada completa."""

    session: IssuedSession
    # Con él, este navegador pasa a ser conocido en esta cuenta (S10-32).
    device_token: str = field(repr=False)
    # Los que quedan, solo si se ha entrado con uno de recuperación.
    recovery_codes_left: int | None = None


async def open_session(
    uow: UnitOfWork,
    user_id: UserId,
    *,
    now: datetime,
    space: AccountSpace = AccountSpace.OWN,
    device: Device = UNKNOWN_DEVICE,
    previous_token: str | None = None,
) -> IssuedSession:
    """Crea la sesión en la unidad de trabajo, sin confirmar.

    ``previous_token`` es la que traía el navegador, y se cierra: una cookie
    fijada por un atacante antes de entrar deja de valer (fijación de sesión).
    """
    if previous_token is not None:
        previous = await uow.accounts.get_session_with_user(hash_token(previous_token))
        if previous is not None:
            await uow.accounts.revoke_session(previous[0].id, now)
    token = new_secret_token()
    session = Session(
        id=SessionId(uuid4()),
        user_id=user_id,
        created_at=now,
        last_seen_at=now,
        expires_at=now + SESSION_TTL,
        revoked_at=None,
        space=space,
        device=device,
    )
    await uow.accounts.add_session(session, hash_token(token))
    return IssuedSession(token=token, expires_at=session.expires_at)
