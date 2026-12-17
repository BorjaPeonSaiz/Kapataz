"""Propuestas del agente para las pruebas de confirmar y descartar (ADR-018).

Para lo que no depende de la herramienta: la propuesta (un cobro con una carga
que no es la de su herramienta) la crea
el dominio (``PendingAction.propose``) con la firma de la configuración de
pruebas y se guarda directamente en el repositorio. ``RecordingExecutor`` hace
de ejecutor de una herramienta de escritura y apunta cada ejecución.
"""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import (
    ExecutionResult,
    ExecutionResultKind,
    PendingAction,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.security.pending_action_signer import HmacPendingActionSigner
from tests.support import TEST_PENDING_ACTION_SECRET

# La misma clave que ``build_pending_action_signer`` con ``make_settings()``.
SIGNER = HmacPendingActionSigner(TEST_PENDING_ACTION_SECRET.encode())
OTHER_SIGNER = HmacPendingActionSigner(b"otra-clave-de-propuestas-0123456789abcdef")
PAYMENT = {
    "factura_id": "8f0c1f8e-6b8a-4a9e-9d7e-2b8f3f0a1c55",
    "importe": "1250.00",
    "fecha": "2026-11-20",
    "forma": "transfer",
}


@dataclass
class RecordingExecutor:
    """Ejecutor falso de una herramienta de escritura: apunta cada propuesta que ejecuta."""

    error: Exception | None = None
    executed: list[PendingActionId] = field(default_factory=list)
    tenants: list[TenantId] = field(default_factory=list)

    async def execute(self, uow: UnitOfWork, action: PendingAction) -> ExecutionResult:
        assert uow is not None
        self.executed.append(action.id)
        self.tenants.append(action.tenant_id)
        if self.error is not None:
            raise self.error
        # Un cobro: el id es el de la propuesta, para que la prueba lo reconozca.
        return ExecutionResult(ExecutionResultKind.PAYMENT, action.id)


def executors_with(executor: RecordingExecutor) -> PendingActionExecutors:
    return PendingActionExecutors({ToolName.PROPOSE_PAYMENT: executor})


def proposal(
    tenant_id: UUID,
    user_id: UUID,
    *,
    at: datetime,
    conversation_id: UUID | None = None,
    signer: HmacPendingActionSigner = SIGNER,
) -> PendingAction:
    return PendingAction.propose(
        id=PendingActionId(uuid4()),
        tenant_id=TenantId(tenant_id),
        user_id=UserId(user_id),
        conversation_id=ConversationId(conversation_id or uuid4()),
        agent_run_id=None,
        tool=ToolName.PROPOSE_PAYMENT,
        arguments=PAYMENT,
        clock=FrozenClock(at),
        signer=signer,
    )


async def store(factory: UnitOfWorkFactory, action: PendingAction) -> PendingAction:
    async with factory() as uow:
        await uow.set_tenant(action.tenant_id)
        await uow.pending_actions.add(action)
        await uow.commit()
    return action


async def stored(factory: UnitOfWorkFactory, action: PendingAction) -> PendingAction:
    """Cómo está la propuesta ahora en el repositorio."""
    async with factory() as uow:
        await uow.set_tenant(action.tenant_id)
        current = await uow.pending_actions.get_for_update(action.id)
    assert current is not None
    return current
