"""Conversaciones del chat y trazas del agente en PostgreSQL (migración 0017).

Implementa ``ConversationStore``, ``ConversationHistory`` y ``AgentTraceStore``.
Cada operación es su propia transacción corta con la cuenta fijada (``set_config('app.tenant_id')``,
ADR-024): RLS filtra cada fila aunque una consulta olvidara el ``tenant_id``.
No usa la unidad de trabajo porque un turno del chat dura lo que tarda el
modelo y no puede tener una transacción abierta todo ese tiempo.

Nada de aquí registra el texto de un mensaje.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import uuid4

from sqlalchemy import delete, exists, func, insert, select, true, tuple_, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kapataz.application.ports.agent import (
    AgentRunRecord,
    AgentStepRecord,
    ConversationCursor,
    ConversationListItem,
    MessageRole,
    PastMessage,
    StoredMessage,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.tools import TOOL_CATALOG, UNKNOWN_TOOL, ToolKind, ToolName
from kapataz.domain.assistant.trace import AgentRunOutcome
from kapataz.infrastructure.persistence.session_config import set_tenant
from kapataz.infrastructure.persistence.tables import (
    AgentRunRow,
    AgentStepRow,
    ConversationMessageRow,
    ConversationRow,
)

_READ_TOOLS = tuple(name.value for name, spec in TOOL_CATALOG.items() if spec.kind is ToolKind.READ)
# Lo que se lee del primer mensaje para el listado: de sobra para una frase.
_OPENING_LENGTH = 300


class PostgresAgentStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    @asynccontextmanager
    async def _tenant(self, tenant_id: TenantId) -> AsyncIterator[AsyncConnection]:
        async with self._engine.connect() as conn, conn.begin():
            await set_tenant(conn, tenant_id)
            yield conn

    # --- ConversationStore -------------------------------------------------

    async def create(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId, *, at: datetime
    ) -> None:
        async with self._tenant(tenant_id) as conn:
            await conn.execute(
                insert(ConversationRow).values(
                    id=conversation_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    created_at=at,
                    last_message_at=at,
                )
            )

    async def recent_messages(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId, *, limit: int
    ) -> tuple[StoredMessage, ...] | None:
        async with self._tenant(tenant_id) as conn:
            if not await self._owns(conn, tenant_id, user_id, conversation_id):
                return None
            rows = (
                await conn.execute(
                    select(ConversationMessageRow.role, ConversationMessageRow.content)
                    .where(
                        ConversationMessageRow.tenant_id == tenant_id,
                        ConversationMessageRow.conversation_id == conversation_id,
                    )
                    .order_by(ConversationMessageRow.position.desc())
                    .limit(limit)
                )
            ).all()
        return tuple(StoredMessage(MessageRole(row.role), row.content) for row in reversed(rows))

    async def append(
        self,
        tenant_id: TenantId,
        conversation_id: ConversationId,
        *,
        role: MessageRole,
        content: str,
        agent_run_id: AgentRunId | None,
        at: datetime,
    ) -> None:
        async with self._tenant(tenant_id) as conn:
            # El UPDATE bloquea la conversación: dos turnos a la vez no cogen la
            # misma posición. GREATEST por si el reloj de otro proceso va detrás.
            locked = await conn.scalar(
                update(ConversationRow)
                .where(
                    ConversationRow.tenant_id == tenant_id,
                    ConversationRow.id == conversation_id,
                )
                .values(last_message_at=func.greatest(ConversationRow.last_message_at, at))
                .returning(ConversationRow.id)
            )
            if locked is None:
                msg = "La conversación no existe en esta cuenta."
                raise LookupError(msg)
            position = await conn.scalar(
                select(func.coalesce(func.max(ConversationMessageRow.position) + 1, 0)).where(
                    ConversationMessageRow.tenant_id == tenant_id,
                    ConversationMessageRow.conversation_id == conversation_id,
                )
            )
            await conn.execute(
                insert(ConversationMessageRow).values(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    conversation_id=conversation_id,
                    position=position,
                    role=role.value,
                    content=content,
                    agent_run_id=agent_run_id,
                    created_at=at,
                )
            )

    # --- ConversationHistory -----------------------------------------------

    async def page(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        *,
        since: datetime,
        after: ConversationCursor | None,
        limit: int,
    ) -> tuple[ConversationListItem, ...]:
        first = (
            select(func.left(ConversationMessageRow.content, _OPENING_LENGTH).label("opening"))
            .where(
                ConversationMessageRow.tenant_id == ConversationRow.tenant_id,
                ConversationMessageRow.conversation_id == ConversationRow.id,
                ConversationMessageRow.created_at >= since,
            )
            .order_by(ConversationMessageRow.position)
            .limit(1)
            .lateral("first_message")
        )
        query = (
            select(ConversationRow.id, ConversationRow.last_message_at, first.c.opening)
            .join(first, true())
            .where(
                ConversationRow.tenant_id == tenant_id,
                ConversationRow.user_id == user_id,
                ConversationRow.last_message_at >= since,
            )
            .order_by(ConversationRow.last_message_at.desc(), ConversationRow.id.desc())
            .limit(limit)
        )
        if after is not None:
            query = query.where(
                tuple_(ConversationRow.last_message_at, ConversationRow.id)
                < tuple_(after.last_message_at, after.id)
            )
        async with self._tenant(tenant_id) as conn:
            rows = (await conn.execute(query)).all()
        return tuple(
            ConversationListItem(ConversationId(row.id), row.last_message_at, row.opening)
            for row in rows
        )

    async def past_messages(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        conversation_id: ConversationId,
        *,
        since: datetime,
        limit: int,
    ) -> tuple[PastMessage, ...] | None:
        consulted = exists().where(
            AgentStepRow.tenant_id == ConversationMessageRow.tenant_id,
            AgentStepRow.agent_run_id == ConversationMessageRow.agent_run_id,
            AgentStepRow.valid.is_(True),
            AgentStepRow.tool.in_(_READ_TOOLS),
        )
        async with self._tenant(tenant_id) as conn:
            if not await self._owns(conn, tenant_id, user_id, conversation_id):
                return None
            rows = (
                await conn.execute(
                    select(
                        ConversationMessageRow.role,
                        ConversationMessageRow.content,
                        ConversationMessageRow.created_at,
                        ConversationMessageRow.agent_run_id,
                        consulted.label("consulted"),
                    )
                    .where(
                        ConversationMessageRow.tenant_id == tenant_id,
                        ConversationMessageRow.conversation_id == conversation_id,
                        ConversationMessageRow.created_at >= since,
                    )
                    .order_by(ConversationMessageRow.position.desc())
                    .limit(limit)
                )
            ).all()
        return tuple(
            PastMessage(
                role=MessageRole(row.role),
                content=row.content,
                created_at=row.created_at,
                agent_run_id=None if row.agent_run_id is None else AgentRunId(row.agent_run_id),
                consulted=row.consulted,
            )
            for row in reversed(rows)
        )

    async def delete(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId
    ) -> bool:
        async with self._tenant(tenant_id) as conn:
            deleted = await conn.scalar(
                delete(ConversationRow)
                .where(
                    ConversationRow.tenant_id == tenant_id,
                    ConversationRow.id == conversation_id,
                    ConversationRow.user_id == user_id,
                )
                .returning(ConversationRow.id)
            )
        return deleted is not None

    async def _owns(
        self,
        conn: AsyncConnection,
        tenant_id: TenantId,
        user_id: UserId,
        conversation_id: ConversationId,
    ) -> bool:
        owned = await conn.scalar(
            select(ConversationRow.id).where(
                ConversationRow.tenant_id == tenant_id,
                ConversationRow.id == conversation_id,
                ConversationRow.user_id == user_id,
            )
        )
        return owned is not None

    # --- AgentTraceStore ---------------------------------------------------

    async def start_run(self, run: AgentRunRecord) -> None:
        async with self._tenant(run.tenant_id) as conn:
            await conn.execute(
                insert(AgentRunRow).values(
                    id=run.id,
                    tenant_id=run.tenant_id,
                    user_id=run.user_id,
                    conversation_id=run.conversation_id,
                    route=run.route.value,
                    prompt_version=run.prompt_version,
                    prompt_hash=run.prompt_hash,
                    iterations=0,
                    started_at=run.started_at,
                )
            )

    async def add_step(self, step: AgentStepRecord) -> None:
        async with self._tenant(step.tenant_id) as conn:
            await conn.execute(
                insert(AgentStepRow).values(
                    id=uuid4(),
                    tenant_id=step.tenant_id,
                    agent_run_id=step.agent_run_id,
                    position=step.position,
                    iteration=step.iteration,
                    tool=step.tool.value if step.tool is not None else UNKNOWN_TOOL,
                    allowed=step.allowed,
                    valid=step.valid,
                    suspicious=step.suspicious,
                    parameters=step.parameters,
                    row_count=step.row_count,
                    duration_ms=step.duration_ms,
                    started_at=step.started_at,
                )
            )

    async def finish_run(
        self,
        tenant_id: TenantId,
        run_id: AgentRunId,
        *,
        model: str | None,
        effort: str | None,
        iterations: int,
        outcome: AgentRunOutcome,
        at: datetime,
    ) -> None:
        async with self._tenant(tenant_id) as conn:
            await conn.execute(
                update(AgentRunRow)
                .where(
                    AgentRunRow.tenant_id == tenant_id,
                    AgentRunRow.id == run_id,
                    AgentRunRow.outcome.is_(None),
                )
                .values(
                    model=model,
                    effort=effort,
                    iterations=iterations,
                    outcome=outcome.value,
                    finished_at=func.greatest(AgentRunRow.started_at, at),
                )
            )

    async def count_tool_calls(
        self, tenant_id: TenantId, tool: ToolName, *, since: datetime
    ) -> int:
        async with self._tenant(tenant_id) as conn:
            count = await conn.scalar(
                select(func.count())
                .select_from(AgentStepRow)
                .where(
                    AgentStepRow.tenant_id == tenant_id,
                    AgentStepRow.tool == tool.value,
                    AgentStepRow.allowed.is_(True),
                    AgentStepRow.valid.is_(True),
                    AgentStepRow.started_at >= since,
                )
            )
        return int(count or 0)

    async def suspicious_result_seen(
        self, tenant_id: TenantId, conversation_id: ConversationId
    ) -> bool:
        async with self._tenant(tenant_id) as conn:
            seen = await conn.scalar(
                select(
                    exists().where(
                        AgentRunRow.tenant_id == tenant_id,
                        AgentRunRow.conversation_id == conversation_id,
                        AgentStepRow.tenant_id == AgentRunRow.tenant_id,
                        AgentStepRow.agent_run_id == AgentRunRow.id,
                        AgentStepRow.suspicious.is_(True),
                    )
                )
            )
        return bool(seen)
