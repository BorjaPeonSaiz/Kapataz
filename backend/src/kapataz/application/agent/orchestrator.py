"""Bucle del agente (ADR-006, ADR-019, ADR-028, ADR-030, §4.6).

Un turno del chat, de principio a fin:

1. Guarda el mensaje del usuario en su conversación y abre la traza
   (``agent_runs``) con la versión y la huella del prompt.
2. Seudonimiza el historial (los 10 últimos mensajes), el mensaje con la
   fecha de hoy y, después, cada resultado (``ChatPrivacy``). La tabla de
   equivalencias es de esta petición y no se guarda (ADR-030).
3. Pregunta al modelo con la lista **fija** de herramientas de la ruta y el
   prompt de sistema versionado: el prefijo de la caché es igual para todas
   las cuentas (ADR-028). El límite de uso de la cuenta lo comprueba el
   modelo medido (``MeteredLlm``) antes de cada petición.
4. Cada llamada a una herramienta pasa, en este orden: los topes (4 por
   respuesta y 8 por turno), la **lista blanca del turno** (``TurnToolPolicy``,
   ADR-019), el esquema Pydantic (con un máximo de llamadas no válidas por
   turno), la restitución de seudónimos por campo (P-06) y las referencias
   cortas (solo las que devolvió una herramienta). Solo entonces se ejecuta.
   Una de escritura nunca se ejecuta: deja una propuesta firmada que confirma
   el usuario en la interfaz (``ProposalDesk``, RN-04), con sus topes (P10).
   Cada llamada queda en ``agent_steps`` con los parámetros sin texto libre.
   Un resultado sospechoso quita las escrituras del resto de la
   **conversación**, no solo del turno (S6-06): el turno siguiente lo sabe
   por la traza y el historial puede llevar lo que el modelo copió de él.
5. Los resultados vuelven al modelo delimitados como dato y seudonimizados;
   la respuesta del modelo con las llamadas vuelve tal cual (``ModelTurn``).
   Como mucho 6 peticiones al modelo por turno.
6. El texto se restituye y sus cifras se comprueban mientras llega
   (``FigureGuard``): cada marcador se cambia por el importe de la
   herramienta, y un importe que no sale de una herramienta no llega al
   usuario (RN-02). La respuesta se guarda con el texto real.

Si algo falla, la traza se cierra con su resultado (``AgentRunOutcome``) y el
error sigue hacia la API, que lo convierte en un evento ``error``. Nada de lo
que se registra lleva texto del usuario, del modelo ni de los resultados.
"""

import asyncio
import logging
import time
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Mapping,
)
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Final
from uuid import UUID, uuid4

from pydantic import ValidationError

from kapataz.application.agent.events import (
    AgentEvent,
    AnswerText,
    ProposalCreated,
    StepValue,
    ToolStepDone,
    ToolUsed,
    TurnFinished,
    TurnStarted,
)
from kapataz.application.agent.executors import ToolContext, ToolExecutor, ToolRegistry
from kapataz.application.agent.figures import (
    FigureBook,
    FigureGuard,
    amounts_in,
    user_amounts,
)
from kapataz.application.agent.llm_binding import LlmBinder
from kapataz.application.agent.privacy import ChatPrivacy
from kapataz.application.agent.prompts import agent_system_prompt
from kapataz.application.agent.proposals import ProposalDesk
from kapataz.application.agent.references import RefTable, UnknownReferenceError
from kapataz.application.agent.results import (
    ToolExecutionError,
    render_error,
    render_result,
)
from kapataz.application.agent.tool_specs import TOOL_SCHEMAS, ToolArguments, tool_definitions
from kapataz.application.interpretation.account_dictionary import AccountDictionarySource
from kapataz.application.ports.agent import (
    AgentRunRecord,
    AgentStepRecord,
    AgentTraceStore,
    ConversationNotFoundError,
    ConversationStore,
    MessageRole,
    StoredMessage,
)
from kapataz.application.ports.llm import (
    AgentStep,
    ChatFinished,
    ChatRequest,
    FinishReason,
    LlmPort,
    LlmUnavailableError,
    TextDelta,
    ToolCallRequested,
    ToolResult,
)
from kapataz.application.ports.pseudonymizer import (
    PseudonymizationError,
    PseudonymizerPort,
    StreamRestorer,
)
from kapataz.application.ports.structured_llm import (
    LlmInvalidOutputError,
    LlmLimitReachedError,
    LlmRefusalError,
    LlmRequestError,
    LlmRoute,
)
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.policy import (
    MAX_LIVE_PROPOSALS_PER_CONVERSATION,
    MAX_PROPOSALS_PER_TURN,
    AgentRoute,
    ToolDecision,
    TurnToolPolicy,
)
from kapataz.domain.assistant.tools import (
    ToolName,
    find_tool,
    traced_arguments,
    traced_tool_name,
)
from kapataz.domain.assistant.trace import AgentRunOutcome
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date

_log = logging.getLogger(__name__)

# Lo que guarda conversation_messages como mucho (CHECK de la 0017).
MAX_STORED_ANSWER: Final = 20000
MAX_ITERATIONS_REPLY: Final = (
    "No he podido terminar esta consulta. Prueba a preguntarlo de otra forma o por partes."
)
_ROUTES: Final = {AgentRoute.CHAT: LlmRoute.CHAT}

# Mensajes de error para el modelo: nuestros, sin datos de la llamada.
NOT_PERMITTED: Final = "Esa herramienta no está permitida en este turno."
WRITE_AFTER_SUSPICIOUS: Final = (
    "En esta conversación ha salido un documento con un texto extraño y por seguridad ya no se "
    "preparan propuestas en ella. Díselo al autónomo: puede pedírtelo en una conversación nueva "
    "o hacerlo desde la aplicación."
)
PROPOSAL_LIMIT: Final = (
    "No se puede preparar otra propuesta: como mucho {per_turn} por turno y {live} pendientes "
    "por conversación. El autónomo tiene que confirmar o descartar antes las que tiene."
)
TOO_MANY_AT_ONCE: Final = "Demasiadas llamadas a la vez: como mucho {limit} por respuesta."
TOO_MANY_IN_TURN: Final = "Se ha llegado al máximo de llamadas a herramientas de este turno."
TOO_MANY_INVALID: Final = "Demasiadas llamadas con parámetros no válidos en este turno."
NOT_AVAILABLE: Final = "Esa consulta todavía no está disponible."
FAILED: Final = "La consulta ha fallado. Puedes decírselo al autónomo."
UNKNOWN_REFERENCE: Final = (
    "La referencia de «{field}» no la ha devuelto ninguna herramienta en este turno: búscala antes."
)

_REJECTIONS: Final = {
    ToolDecision.WRITE_AFTER_SUSPICIOUS: WRITE_AFTER_SUSPICIOUS,
    ToolDecision.PROPOSAL_LIMIT: PROPOSAL_LIMIT.format(
        per_turn=MAX_PROPOSALS_PER_TURN, live=MAX_LIVE_PROPOSALS_PER_CONVERSATION
    ),
}


@dataclass(frozen=True, slots=True)
class AgentLimits:
    """Topes de un turno (Borja, 04/12/2026; ADR-006, ADR-028)."""

    max_iterations: int = 6
    max_parallel_calls: int = 4
    max_calls_per_turn: int = 8
    max_invalid_calls: int = 2
    history_messages: int = 10
    max_output_tokens: int = 4000

    def __post_init__(self) -> None:
        values = (
            self.max_iterations,
            self.max_parallel_calls,
            self.max_calls_per_turn,
            self.history_messages,
            self.max_output_tokens,
        )
        if min(values) < 1 or self.max_invalid_calls < 0:
            msg = "Los topes del agente son positivos."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class PreparedTurn:
    """Un turno ya comprobado: la conversación es del usuario y el historial está leído."""

    user: AuthenticatedUser
    message: str = field(repr=False)
    conversation_id: ConversationId
    new_conversation: bool
    history: tuple[StoredMessage, ...] = field(repr=False)
    # Algún turno anterior recibió un resultado sospechoso (ADR-019, S6-06).
    suspicious_seen: bool = False
    # Propuestas de la conversación que aún se pueden confirmar (P10).
    live_proposals: int = 0


@dataclass(slots=True)
class _Turn:
    """Estado mutable de un turno en curso."""

    run_id: AgentRunId
    privacy: ChatPrivacy
    policy: TurnToolPolicy
    refs: RefTable
    book: FigureBook
    context: ToolContext
    outcome: AgentRunOutcome = AgentRunOutcome.CUT
    iterations: int = 0
    model: str | None = None
    effort: str | None = None
    positions: int = 0
    requested_calls: int = 0
    invalid_calls: int = 0
    results: int = 0
    sources_truncated: bool = False
    answer: list[str] = field(default_factory=list)


class AgentOrchestrator:
    def __init__(
        self,
        *,
        llm: LlmPort,
        binder: LlmBinder,
        pseudonymizer: PseudonymizerPort,
        dictionaries: AccountDictionarySource,
        conversations: ConversationStore,
        traces: AgentTraceStore,
        registry: ToolRegistry,
        proposals: ProposalDesk,
        clock: Clock,
        route: AgentRoute = AgentRoute.CHAT,
        limits: AgentLimits | None = None,
        new_id: Callable[[], UUID] = uuid4,
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._llm = llm
        self._binder = binder
        self._pseudonymizer = pseudonymizer
        self._dictionaries = dictionaries
        self._conversations = conversations
        self._traces = traces
        self._registry = registry
        self._proposals = proposals
        self._clock = clock
        self._route = route
        self._limits = limits or AgentLimits()
        self._new_id = new_id
        self._timer = timer

    async def prepare(
        self, user: AuthenticatedUser, message: str, conversation_id: ConversationId | None
    ) -> PreparedTurn:
        """Comprueba la conversación antes de abrir el flujo: un 404 llega como respuesta HTTP."""
        if conversation_id is None:
            return PreparedTurn(
                user=user,
                message=message,
                conversation_id=ConversationId(self._new_id()),
                new_conversation=True,
                history=(),
            )
        history = await self._conversations.recent_messages(
            user.tenant_id, user.user_id, conversation_id, limit=self._limits.history_messages
        )
        if history is None:
            msg = "La conversación no existe."
            raise ConversationNotFoundError(msg)
        return PreparedTurn(
            user=user,
            message=message,
            conversation_id=conversation_id,
            new_conversation=False,
            history=history,
            suspicious_seen=await self._traces.suspicious_result_seen(
                user.tenant_id, conversation_id
            ),
            live_proposals=await self._proposals.live(user.tenant_id, conversation_id),
        )

    async def run(self, prepared: PreparedTurn) -> AsyncGenerator[AgentEvent]:
        """El turno en streaming. Si algo falla, cierra la traza y deja pasar el error."""
        user = prepared.user
        now = self._clock.now()
        if prepared.new_conversation:
            await self._conversations.create(
                user.tenant_id, user.user_id, prepared.conversation_id, at=now
            )
        await self._conversations.append(
            user.tenant_id,
            prepared.conversation_id,
            role=MessageRole.USER,
            content=prepared.message,
            agent_run_id=None,
            at=now,
        )
        system = agent_system_prompt(self._route)
        run_id = AgentRunId(self._new_id())
        await self._traces.start_run(
            AgentRunRecord(
                id=run_id,
                tenant_id=user.tenant_id,
                user_id=user.user_id,
                conversation_id=prepared.conversation_id,
                route=self._route,
                prompt_version=f"{system.name}-v{system.version}",
                prompt_hash=system.fingerprint,
                started_at=now,
            )
        )
        dictionary = await self._dictionaries.for_tenant(user.tenant_id)
        allowed = frozenset().union(
            *(amounts_in(m.content) for m in prepared.history if m.role is MessageRole.ASSISTANT)
        )
        turn = _Turn(
            run_id=run_id,
            privacy=ChatPrivacy(self._pseudonymizer, dictionary),
            policy=TurnToolPolicy.for_route(
                self._route, live_proposals=prepared.live_proposals
            ).after_result(suspicious=prepared.suspicious_seen),
            refs=RefTable(),
            book=FigureBook(allowed=allowed),
            context=ToolContext(
                tenant_id=user.tenant_id,
                user_id=user.user_id,
                conversation_id=prepared.conversation_id,
                agent_run_id=run_id,
                now=now,
                today=spain_date(now),
                user_amounts=frozenset().union(
                    user_amounts(prepared.message),
                    *(
                        user_amounts(m.content)
                        for m in prepared.history
                        if m.role is MessageRole.USER
                    ),
                ),
            ),
        )
        yield TurnStarted(prepared.conversation_id, run_id)
        guard = FigureGuard(turn.book)
        completed = False
        try:
            async for event in self._loop(prepared, turn, guard):
                yield event
            completed = True
            answer = "".join(turn.answer).strip()
            if answer:
                await self._conversations.append(
                    user.tenant_id,
                    prepared.conversation_id,
                    role=MessageRole.ASSISTANT,
                    content=answer[:MAX_STORED_ANSWER],
                    agent_run_id=run_id,
                    at=self._clock.now(),
                )
            yield TurnFinished(
                turn.outcome, turn.refs.entities(), guard.report, turn.sources_truncated
            )
        except BaseException as error:
            if not completed:
                turn.outcome = _outcome(error)
            raise
        finally:
            await _shielded(self._finish(turn, user, guard))

    async def _loop(
        self, prepared: PreparedTurn, turn: _Turn, guard: FigureGuard
    ) -> AsyncIterator[AgentEvent]:
        llm = self._binder.bind_chat(self._llm, prepared.user.tenant_id, agent_run_id=turn.run_id)
        history = await turn.privacy.history(prepared.history)
        message = await turn.privacy.message(prepared.message, today=turn.context.today)
        system = agent_system_prompt(self._route)
        tools = tool_definitions(self._route)
        answer = _Answer(turn, guard, turn.privacy.restorer())
        steps: list[AgentStep] = []
        for iteration in range(1, self._limits.max_iterations + 1):
            turn.iterations = iteration
            request = ChatRequest(
                route=_ROUTES[self._route],
                system=system,
                tools=tools,
                history=history,
                message=message,
                max_output_tokens=self._limits.max_output_tokens,
                steps=tuple(steps),
            )
            reply = _Reply()
            answer.new_block()
            async for event in llm.stream_chat(request):
                match event:
                    case TextDelta(text=text):
                        if shown := answer.feed(text):
                            yield AnswerText(shown)
                    case ToolCallRequested():
                        reply.calls.append(event)
                    case ChatFinished():
                        reply.finished = event
            finished = reply.done(turn)
            if finished.stop_reason is FinishReason.END_TURN:
                turn.outcome = AgentRunOutcome.OK
                break
            if iteration == self._limits.max_iterations:
                # El modelo sigue pidiendo herramientas: no se ejecutan y el turno se corta.
                turn.outcome = AgentRunOutcome.MAX_ITERATIONS
                answer.new_block()
                if shown := answer.feed(MAX_ITERATIONS_REPLY):
                    yield AnswerText(shown)
                break
            results: list[ToolResult] = []
            async for used in self._answer_calls(turn, reply.calls, iteration, results):
                yield used
            steps.append(AgentStep(finished.model_turn, tuple(results)))
        if tail := answer.flush():
            yield AnswerText(tail)

    async def _answer_calls(
        self,
        turn: _Turn,
        calls: list[ToolCallRequested],
        iteration: int,
        results: list[ToolResult],
    ) -> AsyncIterator[ToolUsed | ToolStepDone | ProposalCreated]:
        """Responde las llamadas de una respuesta, en su orden: un resultado por llamada."""
        for index, call in enumerate(calls):
            async for item in self._call(turn, call, iteration, index):
                if isinstance(item, ToolResult):
                    results.append(item)
                else:
                    yield item

    async def _call(
        self, turn: _Turn, call: ToolCallRequested, iteration: int, index: int
    ) -> AsyncIterator[ToolUsed | ToolStepDone | ProposalCreated | ToolResult]:
        """Una llamada del modelo: comprueba, ejecuta o propone, y deja su traza.

        Emite ``ToolUsed`` justo antes de empezar y, al final, el
        ``ToolResult``. En medio, ``ToolStepDone`` al terminar una consulta
        (también si falla) o ``ProposalCreated`` si ha quedado una propuesta.
        """
        started = self._timer()
        turn.requested_calls += 1
        spec = find_tool(call.name)
        step = _StepDraft(
            tool=spec.name if spec is not None else None, started_at=self._clock.now()
        )
        try:
            admitted = self._admitted(turn, call, index, step)
            yield ToolUsed(admitted.tool)
            if admitted.executor is None:
                action, output = await self._run_tool(
                    turn,
                    admitted,
                    self._proposals.propose(admitted.tool, admitted.context, admitted.arguments),
                )
                # La propuesta ya está guardada: cuenta y se enseña aunque el turno falle después.
                turn.policy = turn.policy.after_proposal()
                yield ProposalCreated(action)
                step_done = None
            else:
                shown = _shown_arguments(turn.refs, admitted.tool, admitted.arguments)
                try:
                    output = await self._run_tool(
                        turn,
                        admitted,
                        admitted.executor.execute(admitted.context, admitted.arguments),
                    )
                except _RejectedCallError:
                    yield ToolStepDone(admitted.tool, shown, row_count=None, failed=True)
                    raise
                step_done = ToolStepDone(
                    admitted.tool, shown, row_count=output.row_count, failed=False
                )
            turn.results += 1
            rendered = render_result(
                admitted.tool.value,
                f"r{turn.results}",
                output,
                refs=turn.refs,
                figures=turn.book,
            )
            content = await turn.privacy.tool_result(rendered)
            step.row_count = output.row_count
            step.suspicious = output.suspicious
            turn.sources_truncated = turn.sources_truncated or output.sources_truncated
            turn.policy = turn.policy.after_result(suspicious=output.suspicious)
            if step_done is not None:
                yield step_done
            yield ToolResult(call_id=call.call_id, content=content)
        except _RejectedCallError as rejection:
            label = traced_tool_name(call.name)
            content = await turn.privacy.fixed(render_error(label, rejection.message))
            yield ToolResult(call_id=call.call_id, content=content, is_error=True)
        finally:
            turn.positions += 1
            record = step.record(
                turn,
                position=turn.positions - 1,
                iteration=iteration,
                duration_ms=round((self._timer() - started) * 1000),
            )
            await _shielded(self._traces.add_step(record))

    def _admitted(
        self, turn: _Turn, call: ToolCallRequested, index: int, step: "_StepDraft"
    ) -> "_AdmittedCall":
        """Topes, lista blanca y validación. Si la llamada no sigue, ``_RejectedCallError``."""
        if index >= self._limits.max_parallel_calls:
            limit = self._limits.max_parallel_calls
            raise _RejectedCallError(TOO_MANY_AT_ONCE.format(limit=limit))
        if turn.requested_calls > self._limits.max_calls_per_turn:
            raise _RejectedCallError(TOO_MANY_IN_TURN)
        spec = find_tool(call.name)
        decision = turn.policy.decide(call.name)
        if not decision.allowed or spec is None:
            raise _RejectedCallError(_REJECTIONS.get(decision, NOT_PERMITTED))
        step.allowed = True
        # Una escritura no tiene ejecutor en el bucle: solo se propone (RN-04).
        writes = decision is ToolDecision.PROPOSE
        executor = None if writes else self._registry.get(spec.name)
        if executor is None and not (writes and self._proposals.has(spec.name)):
            raise _RejectedCallError(NOT_AVAILABLE)
        if turn.invalid_calls >= self._limits.max_invalid_calls:
            step.valid = False
            raise _RejectedCallError(TOO_MANY_INVALID)
        arguments, resolved = self._validated(turn, spec.name, call.arguments, step)
        step.parameters = traced_arguments(spec, {**arguments.model_dump(), **resolved})
        context = replace(turn.context, resolved=resolved, cost_prices=turn.book.unit_prices())
        return _AdmittedCall(spec.name, executor, arguments, context)

    async def _run_tool[T](
        self, turn: _Turn, admitted: "_AdmittedCall", running: Awaitable[T]
    ) -> T:
        """Espera a la consulta o a la propuesta; un fallo vuelve al modelo sin detalles."""
        tool = admitted.tool
        # ``calls`` es el mismo en todo el turno y ya cuenta esta llamada al ejecutarse.
        turn.context.calls[tool] = turn.context.calls.get(tool, 0) + 1
        try:
            return await running
        except ToolExecutionError as error:
            raise _RejectedCallError(error.public_message) from None
        except Exception as error:  # noqa: BLE001 - el modelo recibe un error genérico
            # Solo la herramienta, el tipo del error y el id: nunca el mensaje ni los datos.
            _log.warning(
                "agente_herramienta_fallida herramienta=%s tipo=%s agent_run_id=%s",
                tool.value,
                type(error).__name__,
                turn.run_id,
            )
            raise _RejectedCallError(FAILED) from None

    def _validated(
        self,
        turn: _Turn,
        name: ToolName,
        raw: Mapping[str, Any],
        step: "_StepDraft",
    ) -> tuple[ToolArguments, dict[str, UUID]]:
        """Los parámetros validados, con los seudónimos restituidos por campo y las referencias."""
        schema = TOOL_SCHEMAS[name]
        try:
            parsed = schema.arguments.model_validate(dict(raw))
            restored = turn.privacy.restore_arguments(parsed.model_dump(), schema.restore)
            arguments = schema.arguments.model_validate(restored)
        except ValidationError as error:
            turn.invalid_calls += 1
            step.valid = False
            raise _RejectedCallError(_validation_message(error)) from None
        resolved: dict[str, UUID] = {}
        for field_name, kinds in schema.references.items():
            value = getattr(arguments, field_name)
            if value is None:
                continue
            try:
                resolved[field_name] = turn.refs.resolve(value, kinds)
            except UnknownReferenceError:
                turn.invalid_calls += 1
                step.valid = False
                raise _RejectedCallError(UNKNOWN_REFERENCE.format(field=field_name)) from None
        step.valid = True
        return arguments, resolved

    async def _finish(self, turn: _Turn, user: AuthenticatedUser, guard: FigureGuard) -> None:
        report = guard.report
        await self._traces.finish_run(
            user.tenant_id,
            turn.run_id,
            model=turn.model,
            effort=turn.effort,
            iterations=turn.iterations,
            outcome=turn.outcome,
            at=self._clock.now(),
        )
        _log.info(
            "agente_turno tenant_id=%s agent_run_id=%s resultado=%s iteraciones=%d "
            "llamadas=%d llamadas_no_validas=%d cifras_marcadores=%d "
            "cifras_marcadores_desconocidos=%d cifras_copiadas=%d cifras_no_verificadas=%d",
            user.tenant_id,
            turn.run_id,
            turn.outcome.value,
            turn.iterations,
            turn.requested_calls,
            turn.invalid_calls,
            report.markers,
            report.unknown_markers,
            report.copied_amounts,
            report.unverified_amounts,
        )


@dataclass(slots=True)
class _Reply:
    """Lo que deja una respuesta del modelo: las llamadas y su final."""

    calls: list[ToolCallRequested] = field(default_factory=list)
    finished: ChatFinished | None = None

    def done(self, turn: _Turn) -> ChatFinished:
        if self.finished is None:
            msg = "La respuesta del modelo no ha terminado."
            raise LlmUnavailableError(msg)
        turn.model, turn.effort = self.finished.model, self.finished.effort.value
        return self.finished


class _Answer:
    """El texto que ve el usuario: cifras comprobadas y seudónimos restituidos, en ese orden."""

    def __init__(self, turn: _Turn, guard: FigureGuard, restorer: StreamRestorer) -> None:
        self._turn = turn
        self._guard = guard
        self._restorer = restorer
        self._separate = False

    def new_block(self) -> None:
        """El texto de la siguiente respuesta del modelo va en otro párrafo."""
        self._separate = bool(self._turn.answer)

    def feed(self, text: str) -> str:
        if self._separate:
            text, self._separate = "\n\n" + text, False
        shown = self._restorer.feed(self._guard.feed(text))
        if shown:
            self._turn.answer.append(shown)
        return shown

    def flush(self) -> str:
        tail = self._restorer.feed(self._guard.flush()) + self._restorer.flush()
        if tail:
            self._turn.answer.append(tail)
        return tail


@dataclass(frozen=True, slots=True)
class _AdmittedCall:
    """Una llamada ya comprobada. Sin ``executor`` es de escritura: solo se propone."""

    tool: ToolName
    executor: ToolExecutor | None
    arguments: ToolArguments
    context: ToolContext


class _RejectedCallError(Exception):
    """Una llamada que no se ejecuta: el modelo recibe ``message`` como resultado con error."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


@dataclass(slots=True)
class _StepDraft:
    tool: ToolName | None
    started_at: datetime
    allowed: bool = False
    valid: bool | None = None
    suspicious: bool = False
    parameters: dict[str, Any] = field(default_factory=dict)
    row_count: int | None = None

    def record(
        self, turn: _Turn, *, position: int, iteration: int, duration_ms: int
    ) -> AgentStepRecord:
        keep = self.allowed and self.valid is True
        return AgentStepRecord(
            tenant_id=turn.context.tenant_id,
            agent_run_id=turn.run_id,
            position=position,
            iteration=iteration,
            tool=self.tool,
            allowed=self.allowed,
            valid=self.valid,
            suspicious=self.suspicious,
            parameters=self.parameters if keep else {},
            row_count=self.row_count,
            duration_ms=max(duration_ms, 0),
            started_at=self.started_at,
        )


def _shown_arguments(
    refs: RefTable, tool: ToolName, arguments: ToolArguments
) -> dict[str, StepValue]:
    """Los parámetros de una llamada como se enseñan en el panel (RF-CO-07).

    Ya validados y con los seudónimos restituidos según su campo: son los que
    recibe la herramienta. Cada referencia corta se cambia por su entidad, con
    lo que se sabe de ella en el turno (el nombre del cliente); los vacíos no
    salen. Nada de esto se registra.
    """
    references = TOOL_SCHEMAS[tool].references
    shown: dict[str, StepValue] = {}
    for name, value in arguments.model_dump(mode="json", exclude_none=True).items():
        entity = refs.entity(value) if name in references and isinstance(value, str) else None
        shown[name] = value if entity is None else entity
    return shown


def _validation_message(error: ValidationError) -> str:
    """Qué campos no valen y por qué, sin repetir lo que mandó el modelo."""
    problems = [
        f"{'.'.join(str(part) for part in item['loc']) or 'parámetros'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    ]
    return "Parámetros no válidos. " + "; ".join(problems[:5])


def _outcome(error: BaseException) -> AgentRunOutcome:
    match error:
        case PseudonymizationError():
            return AgentRunOutcome.PSEUDONYMIZATION
        case LlmLimitReachedError():
            return AgentRunOutcome.LIMIT
        case LlmRefusalError():
            return AgentRunOutcome.REFUSAL
        case LlmInvalidOutputError(truncated=True):
            return AgentRunOutcome.CUT
        case LlmUnavailableError() | LlmInvalidOutputError() | LlmRequestError():
            return AgentRunOutcome.UNAVAILABLE
        case _:
            # El cliente se ha ido (cancelación) o un fallo nuestro: el turno se cortó.
            return AgentRunOutcome.CUT


# Escrituras de la traza en curso, protegidas de la cancelación.
_PENDING: set[asyncio.Task[None]] = set()


async def _shielded(write: Coroutine[Any, Any, None]) -> None:
    """La escritura termina aunque quien espera se vaya (el cliente cierra el SSE)."""
    task = asyncio.ensure_future(write)
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)
    await asyncio.shield(task)
