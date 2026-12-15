"""Propuestas de escritura del agente: se preparan, se firman y se guardan (ADR-018, D5, S6-15).

Una herramienta de escritura nunca ejecuta nada. Su **preparador**
(``ProposalDrafter``) convierte los parámetros ya validados, con los
seudónimos restituidos según su campo (P-06), en el contenido de la propuesta
y en lo que verá el modelo; ``ProposalDesk`` lo firma y lo guarda como
``PendingAction``. La operación la hace, al confirmar, su ejecutor
(``PendingActionExecutors``).

- **La tarjeta sale de lo firmado**, nunca del texto del modelo.
- **Solo escrituras.** El registro rechaza una herramienta de lectura.
- **Un fallo no deja nada.** La propuesta se guarda en una transacción propia.
- Los topes de propuestas (P10) los aplica ``TurnToolPolicy``; aquí solo se
  cuentan las vivas de la conversación.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol
from uuid import UUID, uuid4

from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.results import ToolOutput
from kapataz.application.agent.tool_specs import ToolArguments
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.ids import ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import JsonValue, PendingAction, PendingActionSigner
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind, ToolName
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class ProposalDraft:
    """``payload`` es lo que se firma; ``output``, lo que se le cuenta al modelo."""

    payload: Mapping[str, JsonValue] = field(repr=False)
    output: ToolOutput


class ProposalDrafter(Protocol):
    async def draft(
        self, uow: UnitOfWork, context: ToolContext, arguments: ToolArguments
    ) -> ProposalDraft:
        """Prepara la propuesta en la cuenta de ``uow``, sin escribir nada.

        ``ToolExecutionError`` si no puede, con un mensaje sin datos.
        """
        ...


class ProposalDesk:
    """Firma y guarda las propuestas de las herramientas de escritura de esta versión."""

    def __init__(
        self,
        drafters: Mapping[ToolName, ProposalDrafter],
        uow_factory: UnitOfWorkFactory,
        signer: PendingActionSigner,
        clock: Clock,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        for name in drafters:
            if TOOL_CATALOG[name].kind is not ToolKind.WRITE:
                msg = f"La herramienta {name.value} solo lee: no propone nada."
                raise ValueError(msg)
        self._drafters = MappingProxyType(dict(drafters))
        self._uow_factory = uow_factory
        self._signer = signer
        self._clock = clock
        self._new_id = new_id

    def __repr__(self) -> str:
        return f"ProposalDesk(tools={len(self._drafters)})"

    def has(self, tool: ToolName) -> bool:
        return tool in self._drafters

    async def live(self, tenant_id: TenantId, conversation_id: ConversationId) -> int:
        """Propuestas de la conversación que el usuario aún puede confirmar (P10)."""
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.pending_actions.count_live(conversation_id, at=self._clock.now())

    async def propose(
        self, tool: ToolName, context: ToolContext, arguments: ToolArguments
    ) -> tuple[PendingAction, ToolOutput]:
        async with self._uow_factory() as uow:
            await uow.set_tenant(context.tenant_id)
            draft = await self._drafters[tool].draft(uow, context, arguments)
            action = PendingAction.propose(
                id=PendingActionId(self._new_id()),
                tenant_id=context.tenant_id,
                user_id=context.user_id,
                conversation_id=context.conversation_id,
                agent_run_id=context.agent_run_id,
                tool=tool,
                arguments=draft.payload,
                clock=self._clock,
                signer=self._signer,
            )
            await uow.pending_actions.add(action)
            await uow.commit()
        return action, draft.output
