"""Utilidades para las pruebas del bucle del agente con ``FakeLlm`` guionizado (ADR-008).

``agent`` arma un ``AgentOrchestrator`` con dobles en memoria: conversaciones
y trazas (``InMemoryAgentStore``), el diccionario fijo de la cuenta y
ejecutores de guion (``ScriptedExecutor``) que devuelven lo que se les diga y
guardan los parámetros que reciben. ``run_turn`` corre un turno entero y
devuelve los eventos, el texto que ve el usuario y el error, si lo hubo.
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from kapataz.application.agent.events import AgentEvent, AnswerText, ToolUsed, TurnStarted
from kapataz.application.agent.executors import ToolContext, ToolExecutor, ToolRegistry
from kapataz.application.agent.llm_binding import LlmBinder, UnmeteredBinder
from kapataz.application.agent.orchestrator import AgentLimits, AgentOrchestrator
from kapataz.application.agent.proposals import ProposalDesk, ProposalDrafter
from kapataz.application.agent.quote_drafter import QuoteProposalDrafter
from kapataz.application.agent.results import ToolExecutionError, ToolOutput
from kapataz.application.agent.tool_specs import ToolArguments
from kapataz.application.ports.llm import LlmPort
from kapataz.application.ports.pseudonymizer import PseudonymizerPort
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from kapataz.domain.assistant.ids import ConversationId
from kapataz.domain.assistant.tools import ToolName
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.fakes.agent_store import InMemoryAgentStore
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.interpretation_support import StaticDictionary
from tests.pending_action_support import SIGNER

TENANT = TenantId(UUID(int=1))
USER = AuthenticatedUser(
    user_id=UserId(UUID(int=2)),
    tenant_id=TENANT,
    email="ana@example.com",
    session_id=SessionId(UUID(int=3)),
)
OTHER_USER = AuthenticatedUser(
    user_id=UserId(UUID(int=12)),
    tenant_id=TenantId(UUID(int=11)),
    email="luis@example.com",
    session_id=SessionId(UUID(int=13)),
)
# Jueves, 3 de diciembre de 2026, a las 10:00 en Madrid.
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


@dataclass(slots=True)
class ScriptedExecutor:
    """Un ejecutor que devuelve ``output`` (o lo que calcule ``respond``) y guarda cada llamada."""

    output: ToolOutput | None = None
    respond: Callable[[ToolContext, ToolArguments], ToolOutput] | None = None
    error: Exception | None = None
    calls: list[tuple[ToolArguments, Mapping[str, UUID]]] = field(default_factory=list)

    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        self.calls.append((arguments, dict(context.resolved)))
        if self.error is not None:
            raise self.error
        if self.respond is not None:
            return self.respond(context, arguments)
        assert self.output is not None
        return self.output


def failing(message: str) -> ScriptedExecutor:
    return ScriptedExecutor(error=ToolExecutionError(message))


@dataclass(slots=True)
class Agent:
    orchestrator: AgentOrchestrator
    store: InMemoryAgentStore
    clock: FrozenClock
    uow_factory: MemoryUnitOfWorkFactory


def agent(
    llm: LlmPort,
    *,
    executors: Mapping[ToolName, ToolExecutor] | None = None,
    pseudonymizer: PseudonymizerPort | None = None,
    dictionaries: StaticDictionary | None = None,
    store: InMemoryAgentStore | None = None,
    limits: AgentLimits | None = None,
    binder: LlmBinder | None = None,
    clock: FrozenClock | None = None,
    uow_factory: MemoryUnitOfWorkFactory | None = None,
    drafters: Mapping[ToolName, ProposalDrafter] | None = None,
) -> Agent:
    store = store or InMemoryAgentStore()
    factory = uow_factory or MemoryUnitOfWorkFactory()
    if drafters is None:
        drafters = {ToolName.PROPOSE_QUOTE: QuoteProposalDrafter()}
    clock = clock or FrozenClock(NOW)
    orchestrator = AgentOrchestrator(
        llm=llm,
        binder=binder or UnmeteredBinder(),
        pseudonymizer=pseudonymizer or FakePseudonymizer(),
        dictionaries=dictionaries or StaticDictionary(),
        conversations=store,
        traces=store,
        registry=ToolRegistry(executors or {}),
        proposals=ProposalDesk(drafters, factory, SIGNER, clock),
        clock=clock,
        limits=limits,
    )
    return Agent(orchestrator, store, clock, factory)


@dataclass(frozen=True, slots=True)
class TurnResult:
    events: tuple[AgentEvent, ...]
    error: BaseException | None

    @property
    def text(self) -> str:
        return "".join(event.text for event in self.events if isinstance(event, AnswerText))

    @property
    def tools(self) -> list[ToolName]:
        return [event.tool for event in self.events if isinstance(event, ToolUsed)]

    @property
    def conversation_id(self) -> ConversationId:
        started = self.events[0]
        assert isinstance(started, TurnStarted)
        return started.conversation_id

    @property
    def last(self) -> AgentEvent:
        return self.events[-1]


async def _turn(
    orchestrator: AgentOrchestrator,
    message: str,
    conversation_id: ConversationId | None,
    user: AuthenticatedUser,
) -> TurnResult:
    events: list[AgentEvent] = []
    try:
        prepared = await orchestrator.prepare(user, message, conversation_id)
        async for event in orchestrator.run(prepared):
            events.append(event)  # noqa: PERF401 - hay que guardar lo llegado antes del error
    except Exception as error:  # noqa: BLE001 - la prueba mira el error
        return TurnResult(tuple(events), error)
    return TurnResult(tuple(events), None)


def run_turn(
    orchestrator: AgentOrchestrator,
    message: str,
    conversation_id: ConversationId | None = None,
    *,
    user: AuthenticatedUser = USER,
) -> TurnResult:
    return asyncio.run(_turn(orchestrator, message, conversation_id, user))


def texts(items: Sequence[object]) -> list[str]:
    return [item.text for item in items if isinstance(item, AnswerText)]
