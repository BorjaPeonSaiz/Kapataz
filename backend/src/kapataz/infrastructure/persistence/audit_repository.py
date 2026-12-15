"""Registro de eventos de negocio en ``audit_events`` (ADR-035, migración 0019).

Solo inserta y lee: la tabla rechaza UPDATE y DELETE (``KZA01``) y el rol de
la aplicación no tiene esos permisos. Filtra por la cuenta fijada y RLS
vuelve a hacerlo.
"""

from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import (
    AuditActor,
    AuditEvent,
    AuditEventId,
    AuditEventType,
    details_from_json,
)
from kapataz.infrastructure.persistence.tables import AuditEventRow
from kapataz.infrastructure.persistence.tenant_scope import TenantScope


class SqlAuditEventRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, event: AuditEvent) -> None:
        self._scope.check(event.tenant_id)
        await self._session.execute(
            insert(AuditEventRow).values(
                id=event.id,
                tenant_id=event.tenant_id,
                occurred_at=event.occurred_at,
                actor=event.actor.value,
                user_id=event.user_id,
                event_type=event.event_type.value,
                subject_kind=event.subject_kind.value,
                subject_id=event.subject_id,
                details=event.details_json(),
            )
        )

    async def list_for_subject(self, subject_id: UUID) -> tuple[AuditEvent, ...]:
        # ix_audit_events_tenant_id_subject_id (tenant_id, subject_id, occurred_at).
        rows = await self._session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.tenant_id == self._scope.tenant_id,
                AuditEventRow.subject_id == subject_id,
            )
            .order_by(AuditEventRow.occurred_at, AuditEventRow.id)
        )
        return tuple(_to_domain(row) for row in rows)


def _to_domain(row: AuditEventRow) -> AuditEvent:
    actor = AuditActor(row.actor)
    event_type = AuditEventType(row.event_type)
    return AuditEvent(
        id=AuditEventId(row.id),
        tenant_id=TenantId(row.tenant_id),
        occurred_at=row.occurred_at,
        actor=actor,
        user_id=None if row.user_id is None else UserId(row.user_id),
        event_type=event_type,
        subject_id=row.subject_id,
        details=details_from_json(event_type, actor, row.details),
    )
