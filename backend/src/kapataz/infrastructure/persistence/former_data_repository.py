"""Datos anteriores (``former_party_data``, migraciones 0042 y 0043)."""

from collections.abc import Collection
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, delete, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from kapataz.domain.former_data import FormerDataKind, FormerDatum
from kapataz.infrastructure.persistence.tables import FormerPartyDataRow
from kapataz.infrastructure.persistence.tenant_scope import TenantScope


class SqlFormerDataRepository[OwnerId: UUID]:
    """``owner`` es la columna del dueño: ``customer_id``, ``supplier_id`` o ``professional_id``."""

    def __init__(
        self, session: AsyncSession, scope: TenantScope, owner: InstrumentedAttribute[UUID | None]
    ) -> None:
        self._session = session
        self._scope = scope
        self._owner = owner

    async def remember(self, owner_id: OwnerId, data: Collection[FormerDatum]) -> None:
        if not data:
            return
        rows = [
            {
                "id": uuid4(),
                "tenant_id": self._scope.tenant_id,
                self._owner.key: owner_id,
                "kind": datum.kind.value,
                "value": datum.value,
            }
            for datum in data
        ]
        await self._session.execute(
            pg_insert(FormerPartyDataRow).values(rows).on_conflict_do_nothing()
        )

    async def of(self, owner_id: OwnerId) -> tuple[FormerDatum, ...]:
        return await self._read(self._owner == owner_id, limit=None)

    async def recent(self, *, limit: int | None) -> tuple[FormerDatum, ...]:
        return await self._read(self._owner.is_not(None), limit=limit)

    async def forget(self, data: Collection[FormerDatum]) -> tuple[OwnerId, ...]:
        if not data:
            return ()
        row = FormerPartyDataRow
        deleted = await self._session.scalars(
            delete(row)
            .where(
                row.tenant_id == self._scope.tenant_id,
                self._owner.is_not(None),
                tuple_(row.kind, row.value).in_([(d.kind.value, d.value) for d in data]),
            )
            .returning(self._owner)
            .execution_options(synchronize_session=False)
        )
        return tuple(cast("OwnerId", owner_id) for owner_id in deleted)

    async def _read(
        self, wanted: ColumnElement[bool], *, limit: int | None
    ) -> tuple[FormerDatum, ...]:
        row = FormerPartyDataRow
        found = await self._session.execute(
            select(row.kind, row.value)
            .where(row.tenant_id == self._scope.tenant_id, wanted)
            .order_by(row.recorded_at.desc(), row.id)
            .limit(limit)
        )
        return tuple(FormerDatum(FormerDataKind(kind), value) for kind, value in found)
