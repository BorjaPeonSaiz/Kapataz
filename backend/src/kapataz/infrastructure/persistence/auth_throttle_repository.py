"""Contadores del límite de intentos sobre PostgreSQL (ADR-025, migración 0034)."""

from datetime import datetime

from sqlalchemy import ColumnElement, and_, delete, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.domain.accounts.throttling import KEPT_ON_RECOVERY, Attempts, ThrottleKey
from kapataz.infrastructure.persistence.tables import AuthThrottleRow


class SqlAuthThrottleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock(self, key: ThrottleKey, at: datetime) -> Attempts:
        # Una sola orden crea la fila o la bloquea: entre dos no se puede colar
        # la limpieza, que la borraría.
        upsert = insert(AuthThrottleRow).values(
            scope=key.scope.value,
            email_hash=key.email_hash,
            ip_hash=key.ip_hash,
            attempts=[],
            updated_at=at,
        )
        attempts = await self._session.scalar(
            upsert.on_conflict_do_update(
                index_elements=["email_hash", "ip_hash", "scope"],
                set_={"updated_at": upsert.excluded.updated_at},
            ).returning(AuthThrottleRow.attempts)
        )
        return tuple(attempts or ())

    async def save(self, key: ThrottleKey, attempts: Attempts, at: datetime) -> None:
        if not attempts:
            await self._session.execute(delete(AuthThrottleRow).where(_is(key)))
            return
        await self._session.execute(
            update(AuthThrottleRow)
            .where(_is(key))
            .values(attempts=list(attempts), updated_at=at)
            .execution_options(synchronize_session=False)
        )

    async def clear_email(self, email_hash: str) -> None:
        # Por el principio de la clave primaria.
        await self._session.execute(
            delete(AuthThrottleRow).where(
                AuthThrottleRow.email_hash == email_hash,
                AuthThrottleRow.scope.not_in([scope.value for scope in KEPT_ON_RECOVERY]),
            )
        )

    async def purge(self, before: datetime) -> int:
        # ix_auth_throttles_updated_at. Los bloqueados se saltan: esperar por ellos,
        # con otros ya cogidos, podría cruzarse con una entrada.
        key = (AuthThrottleRow.email_hash, AuthThrottleRow.ip_hash, AuthThrottleRow.scope)
        old = (
            select(*key)
            .where(AuthThrottleRow.updated_at < before)
            .with_for_update(skip_locked=True)
        )
        deleted = await self._session.scalars(
            delete(AuthThrottleRow)
            .where(tuple_(*key).in_(old))
            .returning(AuthThrottleRow.scope)
            .execution_options(synchronize_session=False)
        )
        return len(deleted.all())


def _is(key: ThrottleKey) -> ColumnElement[bool]:
    return and_(
        AuthThrottleRow.email_hash == key.email_hash,
        AuthThrottleRow.ip_hash == key.ip_hash,
        AuthThrottleRow.scope == key.scope.value,
    )
