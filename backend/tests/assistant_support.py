"""Filas del agente para las pruebas de integración (migración 0017).

Todavía no hay repositorios del agente (fases 2.1 a 2.3 del Bloque 6): las
filas se insertan con SQL y el rol de la app, con la cuenta fijada, igual que
lo harán los repositorios. La propuesta la construye el dominio, con su firma
y su huella reales.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolName, traced_arguments
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.security.pending_action_signer import HmacPendingActionSigner
from tests.billing_support import SEED_AT
from tests.integration.conftest import APP_ROLE, TestDatabase
from tests.integration.persistence.sql_support import Statement, run_transaction

SIGNER = HmacPendingActionSigner(bytes(range(32)))
PROMPT_HASH = "a" * 64

INSERT_USER = (
    "INSERT INTO users (id, tenant_id, email, password_hash, email_verified_at, created_at) "
    "VALUES (:id, :tenant, :email, 'hash-de-prueba', NULL, :at)"
)
INSERT_CONVERSATION = (
    "INSERT INTO conversations (id, tenant_id, user_id, created_at, last_message_at) "
    "VALUES (:id, :tenant, :user, :at, :at)"
)
INSERT_RUN = (
    "INSERT INTO agent_runs (id, tenant_id, user_id, conversation_id, route, prompt_version, "
    "prompt_hash, model, effort, iterations, outcome, started_at, finished_at) "
    "VALUES (:id, :tenant, :user, :conversation, 'chat', 'chat-v1', :prompt_hash, "
    "'claude-opus-5-5', 'medium', 2, 'ok', :at, :at)"
)
INSERT_MESSAGE = (
    "INSERT INTO conversation_messages "
    "(id, tenant_id, conversation_id, position, role, content, agent_run_id, created_at) "
    "VALUES (:id, :tenant, :conversation, :position, :role, :content, :run, :at)"
)
INSERT_STEP = (
    "INSERT INTO agent_steps (id, tenant_id, agent_run_id, position, iteration, tool, allowed, "
    "valid, suspicious, parameters, row_count, duration_ms, started_at) "
    "VALUES (:id, :tenant, :run, :position, 1, :tool, :allowed, :valid, false, "
    "CAST(:parameters AS jsonb), :row_count, 12, :at)"
)
INSERT_PENDING_ACTION = (
    "INSERT INTO pending_actions (id, tenant_id, user_id, conversation_id, agent_run_id, tool, "
    "payload, content_hash, signature, status, created_at, expires_at, resolved_at, executed_at) "
    "VALUES (:id, :tenant, :user, :conversation, :run, :tool, :payload, :content_hash, "
    ":signature, :status, :created_at, :expires_at, :resolved_at, :executed_at)"
)


@dataclass(frozen=True, slots=True)
class AgentRows:
    """Una fila en cada tabla del agente de una cuenta."""

    user_id: UserId
    conversation_id: ConversationId
    agent_run_id: AgentRunId
    user_message_id: UUID
    assistant_message_id: UUID
    agent_step_id: UUID
    pending_action_id: PendingActionId


def propose(
    tenant_id: TenantId,
    user_id: UserId,
    conversation_id: ConversationId,
    agent_run_id: AgentRunId | None,
    at: datetime = SEED_AT,
) -> PendingAction:
    return PendingAction.propose(
        id=PendingActionId(uuid4()),
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_id=conversation_id,
        agent_run_id=agent_run_id,
        tool=ToolName.PROPOSE_PAYMENT,
        arguments={
            "factura_id": str(uuid4()),
            "importe": "1250.00",
            "fecha": "2026-11-20",
            "forma": "transfer",
            "nota": "Cobro de la reforma del baño de Marta López",
        },
        clock=FrozenClock(at),
        signer=SIGNER,
    )


def pending_action_params(action: PendingAction) -> dict[str, Any]:
    return {
        "id": action.id,
        "tenant": action.tenant_id,
        "user": action.user_id,
        "conversation": action.conversation_id,
        "run": action.agent_run_id,
        "tool": action.tool.value,
        "payload": action.payload,
        "content_hash": action.fingerprint.value,
        "signature": action.signature.value,
        "status": action.status.value,
        "created_at": action.created_at,
        "expires_at": action.expires_at,
        "resolved_at": action.resolved_at,
        "executed_at": action.executed_at,
    }


def user_statement(tenant_id: TenantId, user_id: UserId, at: datetime = SEED_AT) -> Statement:
    return (
        INSERT_USER,
        {"id": user_id, "tenant": tenant_id, "email": f"{user_id.hex}@example.com", "at": at},
    )


def add_agent_rows(
    database: TestDatabase,
    tenant_id: TenantId,
    *,
    at: datetime = SEED_AT,
    user_of: TenantId | None = None,
) -> AgentRows:
    """Usuario, conversación con pregunta y respuesta, turno, paso y propuesta pendiente.

    ``user_of`` es la cuenta del usuario, si no es ``tenant_id``: en una
    demostración actúa el de su cuenta padre.
    """
    user_id = UserId(uuid4())
    conversation_id = ConversationId(uuid4())
    run_id = AgentRunId(uuid4())
    question, answer, step = uuid4(), uuid4(), uuid4()
    action = propose(tenant_id, user_id, conversation_id, run_id, at)
    base = {"tenant": tenant_id, "at": at}
    parameters = traced_arguments(
        TOOL_CATALOG[ToolName.TOTAL_INVOICED],
        {"desde": "2026-01-01", "hasta": "2026-11-30", "agrupar_por": "mes"},
    )
    statements: list[Statement] = [
        user_statement(user_of or tenant_id, user_id, at),
        (INSERT_CONVERSATION, {**base, "id": conversation_id, "user": user_id}),
        (
            INSERT_RUN,
            {
                **base,
                "id": run_id,
                "user": user_id,
                "conversation": conversation_id,
                "prompt_hash": PROMPT_HASH,
            },
        ),
        (
            INSERT_MESSAGE,
            {
                **base,
                "id": question,
                "conversation": conversation_id,
                "position": 0,
                "role": "user",
                "content": "¿Cuánto le facturé a Marta López este año?",
                "run": None,
            },
        ),
        (
            INSERT_MESSAGE,
            {
                **base,
                "id": answer,
                "conversation": conversation_id,
                "position": 1,
                "role": "assistant",
                "content": "Este año le has facturado 3.450,00 € en dos facturas.",
                "run": run_id,
            },
        ),
        (
            INSERT_STEP,
            {
                **base,
                "id": step,
                "run": run_id,
                "position": 0,
                "tool": ToolName.TOTAL_INVOICED.value,
                "allowed": True,
                "valid": True,
                "parameters": json.dumps(parameters),
                "row_count": 2,
            },
        ),
        (INSERT_PENDING_ACTION, pending_action_params(action)),
    ]
    run_transaction(database, APP_ROLE, statements, tenant_id=tenant_id)
    return AgentRows(
        user_id=user_id,
        conversation_id=conversation_id,
        agent_run_id=run_id,
        user_message_id=question,
        assistant_message_id=answer,
        agent_step_id=step,
        pending_action_id=action.id,
    )


def later(at: datetime, minutes: int) -> datetime:
    return at + timedelta(minutes=minutes)
