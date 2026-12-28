"""Sesiones abiertas: verlas y cerrarlas (RF-AC-02, K7, ADR-025)."""

from uuid import UUID

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.errors import SessionNotFoundError
from kapataz.domain.accounts.model import AuthenticatedUser, Session
from kapataz.domain.clock import Clock


class ListOpenSessions:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, user: AuthenticatedUser) -> tuple[Session, ...]:
        """Las que siguen valiendo, la de esta petición primero y luego las más recientes."""
        async with self._uow_factory() as uow:
            sessions = await uow.accounts.active_sessions(user.user_id, self._clock.now())
        return tuple(sorted(sessions, key=lambda session: session.id != user.session_id))


class CloseSession:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, user: AuthenticatedUser, session_id: UUID) -> None:
        """Lanza ``SessionNotFoundError`` si no es una sesión abierta de esa persona."""
        now = self._clock.now()
        async with self._uow_factory() as uow:
            sessions = await uow.accounts.active_sessions(user.user_id, now)
            found = next((session for session in sessions if session.id == session_id), None)
            if found is None:
                raise SessionNotFoundError("No es una sesión abierta de esta persona.")
            await uow.accounts.revoke_session(found.id, now)
            await uow.commit()


class CloseOtherSessions:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, user: AuthenticatedUser) -> None:
        """Todas menos la de esta petición."""
        async with self._uow_factory() as uow:
            # Con el usuario bloqueado, una entrada a la vez espera o ya ha creado la suya.
            await uow.accounts.get_user_for_update(user.user_id)
            await uow.accounts.revoke_all_sessions(
                user.user_id, self._clock.now(), keep=user.session_id
            )
            await uow.commit()
