"""Propuestas del agente de la cuenta fijada (``pending_actions``, migración 0017, ADR-018).

Filtra por la cuenta de la unidad de trabajo y RLS lo vuelve a hacer. La
lectura para confirmar o descartar bloquea la fila (``FOR UPDATE``): un doble
clic espera a la primera petición y encuentra la propuesta ya resuelta. Se
busca por la clave primaria (``pk_pending_actions``).

Solo se actualizan ``status``, ``resolved_at``, ``executed_at`` y el resultado
(``result_kind``, ``result_id``, al ejecutarse), las columnas que la app puede
cambiar; el trigger ``pending_actions_check_update`` (``KZR04``) rechaza
cualquier otra cosa.
"""

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.pending_actions import ProposalRef
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import (
    ExecutionResult,
    ExecutionResultKind,
    PayloadFingerprint,
    PendingAction,
    PendingActionSignature,
    PendingActionStatus,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.infrastructure.persistence.tables import PendingActionRow
from kapataz.infrastructure.persistence.tenant_scope import TenantScope


class SqlPendingActionRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, action: PendingAction) -> None:
        self._scope.check(action.tenant_id)
        self._session.add(
            PendingActionRow(
                id=action.id,
                tenant_id=action.tenant_id,
                user_id=action.user_id,
                conversation_id=action.conversation_id,
                agent_run_id=action.agent_run_id,
                tool=action.tool.value,
                payload=action.payload,
                content_hash=action.fingerprint.value,
                signature=action.signature.value,
                status=action.status.value,
                created_at=action.created_at,
                expires_at=action.expires_at,
                resolved_at=action.resolved_at,
                executed_at=action.executed_at,
                **_result_values(action.result),
            )
        )
        await self._session.flush()

    async def get(self, action_id: PendingActionId) -> PendingAction | None:
        row = await self._session.scalar(
            select(PendingActionRow)
            .where(
                PendingActionRow.tenant_id == self._scope.tenant_id,
                PendingActionRow.id == action_id,
            )
            .execution_options(populate_existing=True)
        )
        return None if row is None else _to_domain(row)

    async def count_live(self, conversation_id: ConversationId, *, at: datetime) -> int:
        total = await self._session.scalar(
            select(func.count())
            .select_from(PendingActionRow)
            .where(
                PendingActionRow.tenant_id == self._scope.tenant_id,
                PendingActionRow.conversation_id == conversation_id,
                PendingActionRow.status == PendingActionStatus.PENDING.value,
                PendingActionRow.expires_at > at,
            )
        )
        return total or 0

    async def of_conversation(self, conversation_id: ConversationId) -> tuple[ProposalRef, ...]:
        rows = await self._session.execute(
            select(PendingActionRow.id, PendingActionRow.agent_run_id, PendingActionRow.created_at)
            .where(
                PendingActionRow.tenant_id == self._scope.tenant_id,
                PendingActionRow.conversation_id == conversation_id,
            )
            .order_by(PendingActionRow.created_at, PendingActionRow.id)
        )
        return tuple(
            ProposalRef(
                PendingActionId(row.id),
                None if row.agent_run_id is None else AgentRunId(row.agent_run_id),
                row.created_at,
            )
            for row in rows
        )

    async def get_for_update(self, action_id: PendingActionId) -> PendingAction | None:
        row = (
            await self._session.execute(
                select(PendingActionRow)
                .where(
                    PendingActionRow.tenant_id == self._scope.tenant_id,
                    PendingActionRow.id == action_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        return None if row is None else _to_domain(row)

    async def save(self, action: PendingAction) -> None:
        self._scope.check(action.tenant_id)
        await self._session.execute(
            update(PendingActionRow)
            .where(
                PendingActionRow.tenant_id == self._scope.tenant_id,
                PendingActionRow.id == action.id,
            )
            .values(
                status=action.status.value,
                resolved_at=action.resolved_at,
                executed_at=action.executed_at,
                **_result_values(action.result),
            )
            .execution_options(synchronize_session=False)
        )


def _result_values(result: ExecutionResult | None) -> dict[str, object]:
    if result is None:
        return {"result_kind": None, "result_id": None}
    return {"result_kind": result.kind.value, "result_id": result.id}


def _to_domain(row: PendingActionRow) -> PendingAction:
    result = None
    if row.result_kind is not None and row.result_id is not None:
        result = ExecutionResult(ExecutionResultKind(row.result_kind), row.result_id)
    return PendingAction(
        id=PendingActionId(row.id),
        tenant_id=TenantId(row.tenant_id),
        user_id=UserId(row.user_id),
        conversation_id=ConversationId(row.conversation_id),
        agent_run_id=None if row.agent_run_id is None else AgentRunId(row.agent_run_id),
        tool=ToolName(row.tool),
        payload=row.payload,
        fingerprint=PayloadFingerprint(row.content_hash),
        signature=PendingActionSignature(row.signature),
        status=PendingActionStatus(row.status),
        created_at=row.created_at,
        expires_at=row.expires_at,
        resolved_at=row.resolved_at,
        executed_at=row.executed_at,
        result=result,
    )
