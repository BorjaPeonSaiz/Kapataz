"""Contabilidad y límite del uso de IA de cada cuenta (ADR-028, RF-UC-01, RF-UC-02, LLM10).

``MeteredStructuredLlm`` decora ``StructuredLlmPort`` para una cuenta (y, en
la ingesta, un documento); ``MeteredLlm``, el chat (``LlmPort``) para una
cuenta y un turno del agente, que queda en ``ai_usage.agent_run_id``. Las dos
cuentan contra el mismo límite (Borja, 04/12/2026). Cada petición:

0. **Comprueba que la ruta tiene modelo y ``effort``** (``AiSettingsPort``).
   Si el superadministrador no los ha fijado, lanza ``LlmNotConfiguredError``
   sin reservar: no queda en ``ai_usage`` una fila fallida con 0 tokens de
   una petición que nunca pudo salir.
1. **Comprueba el límite antes de enviar nada** y reserva, en una transacción
   con el uso de la cuenta bloqueado: lo consumido en el mes más lo reservado
   por las peticiones en curso tiene que quedar por debajo del límite. Si no,
   lanza ``LlmLimitReachedError`` sin llamar a Claude; la ingesta deja el
   documento en ``ai_limit_reached`` y el chat, el turno en ``limite``. La
   reserva es la entrada estimada más el tope de salida de la petición, con
   sus pesos (``reserved_tokens``): dos tareas de la misma cuenta cerca del
   límite no pasan las dos.

   - **Espacio de demostración** (RF-CF-04, RN-13; fase 2.3 del Bloque 6): la
     cuenta y su espacio comparten **un solo** límite, el de la cuenta. Se
     suman los dos usos y se bloquea la fila de la cuenta padre, así que las
     peticiones de la cuenta y las de su espacio se esperan entre sí. El
     espacio no tiene límite propio: si lo tuviera, la demostración duplicaría
     lo que incluye la cuota.
   - **Tope global** (``AiLimits.platform``): lo consumido y lo
     reservado por todas las cuentas en el mes, con los mismos pesos, tiene
     que quedar por debajo del tope. Lo suma ``global_ai_usage`` (migración
     0017), porque RLS no deja sumar entre cuentas. No se bloquea entre
     cuentas, a propósito: sería poner en fila todas las peticiones de la
     plataforma. Dos cuentas a la vez cerca del tope pueden pasar las dos; el
     exceso es como mucho lo que reservan las peticiones simultáneas, y la
     segunda barrera es el límite de gasto de la consola de Anthropic (Borja,
     08/12/2026). Alcanzado, lanza ``GlobalLimitReachedError``: el chat dice
     «el asistente no está disponible» (``unavailable``) y no «has llegado a
     tu límite», porque la cuenta no lo ha gastado; la ingesta deja el
     documento en ``ai_unavailable`` y no en ``ai_limit_reached``.
2. **Llama al modelo** con la transacción ya cerrada: la respuesta tarda.
3. **Registra lo gastado** en otra transacción: los tokens que informa la
   API, también cuando la respuesta no sirve (``LlmAnsweredError``). Si la
   petición falla sin respuesta o se cancela (el tope de tiempo de la
   ingesta), se cierra sin tokens.

Si el proceso muere entre 1 y 3, la reserva deja de contar pasado
``pending_ttl``.

**Admisión del turno del chat** (``check_admission``, S6-04): antes de
guardar el mensaje y de seudonimizarlo, el chat comprueba lo mismo que el
paso 1, sin reservar ni bloquear nada. Una cuenta sin cupo (o con el tope
global alcanzado, o la ruta sin modelo) no gasta CPU de spaCy ni escribe.
No sustituye a la reserva: cada petición al modelo reserva igual.

**Unidad: tokens de entrada equivalentes** (``CostWeights``, límite por coste
ponderado, Borja, 04/12/2026): lo consumido y lo reservado se cuentan con el
precio de cada partida respecto a la entrada. La reserva no sabe qué parte
saldrá de la caché y la cuenta toda como entrada: es prudente.

Nada de la petición ni de la respuesta se guarda: solo la cuenta, el
documento, la ruta, el modelo, los tokens y las horas (``ai_usage``).
"""

import asyncio
import json
import logging
import math
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, tzinfo
from typing import Final
from uuid import UUID, uuid4

from pydantic import BaseModel

from kapataz.application.interpretation.schemas import output_json_schema
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus, AiUsageTotals
from kapataz.application.ports.ingestion import DocumentInterpreterPort, Interpretation
from kapataz.application.ports.llm import (
    ChatEvent,
    ChatRequest,
    LlmPort,
    TextDelta,
    UsageReported,
)
from kapataz.application.ports.pdf import DocumentText
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.structured_llm import (
    AiSettingsPort,
    GlobalLimitReachedError,
    LlmAnsweredError,
    LlmLimitReachedError,
    LlmNotConfiguredError,
    LlmRoute,
    LlmUsage,
    StructuredLlmPort,
    StructuredReply,
    StructuredRequest,
    render_document,
)
from kapataz.domain.accounts.model import TenantId, TenantKind, demo_tenant_id
from kapataz.domain.ai_usage.model import (
    AiLimits,
    CostWeights,
    TokenCount,
    usage_month_end,
    usage_month_start,
)
from kapataz.domain.assistant.ids import AgentRunId
from kapataz.domain.clock import Clock
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument
from kapataz.domain.spain_time import SPAIN_TIMEZONE

# Más que lo que puede durar una petición con sus reintentos (90 s por intento
# y dos reintentos en ClaudeStructuredLlm): una reserva más vieja es de un
# proceso que murió sin cerrarla.
PENDING_TTL: Final = timedelta(minutes=10)

_log = logging.getLogger(__name__)

LIMIT_REACHED_MESSAGE: Final = "La cuenta ha agotado su límite mensual de uso de IA."
GLOBAL_LIMIT_REACHED_MESSAGE: Final = "Se ha alcanzado el tope global de uso de IA de este mes."
NOT_CONFIGURED_MESSAGE: Final = "El superadministrador no ha fijado el modelo de esta ruta."

# Entrada estimada de la reserva (LLM10): caracteres / RESERVATION_CHARS_PER_TOKEN,
# redondeado hacia arriba. Prudente a propósito: menos caracteres por token que
# el escenario pesimista de la estimación de la evaluación (1,7; docs/04 §4.1),
# porque una reserva corta deja pasar una petición que no cabe y una larga solo
# adelanta un poco el límite. Cuenta el prompt de sistema, el documento
# delimitado, la tarea y el esquema de salida, que también es entrada. Se
# revisa con el uso real de la primera ejecución de pago (docs/04 §4.1).
RESERVATION_CHARS_PER_TOKEN: Final = 1.5
# Lo que la API añade y no vemos: el prompt que inyecta para la salida
# estructurada y el marco de los mensajes (docs/04 §4.1 supone 150-400).
REQUEST_OVERHEAD_TOKENS: Final = 500

# Cierres de ``ai_usage`` en curso, protegidos de la cancelación (``_settle``).
_SETTLING: set[asyncio.Task[None]] = set()


def estimated_input_tokens[T: BaseModel](request: StructuredRequest[T]) -> int:
    """Tokens de entrada de la petición, estimados por caracteres antes de enviarla."""
    schema = json.dumps(
        output_json_schema(request.output), ensure_ascii=False, separators=(",", ":")
    )
    chars = (
        len(request.system.text)
        + len(render_document(request.document))
        + len(request.task.text)
        + len(schema)
    )
    return math.ceil(chars / RESERVATION_CHARS_PER_TOKEN) + REQUEST_OVERHEAD_TOKENS


def reserved_tokens[T: BaseModel](
    request: StructuredRequest[T], weights: CostWeights | None = None
) -> int:
    """Lo que reserva una petición: su entrada estimada más su tope de salida, ponderados."""
    return (weights or CostWeights()).cost(
        input_tokens=estimated_input_tokens(request), output_tokens=request.max_output_tokens
    )


# Lo que se supone que ocupa, de entrada, la respuesta del modelo que vuelve en
# la iteración siguiente cuando aún no se sabe su salida (no debería pasar:
# cada iteración la precede una petición medida).
MODEL_TURN_FALLBACK_TOKENS: Final = 2_000


def estimated_chat_input_tokens(request: ChatRequest, previous_outputs: int = 0) -> int:
    """Tokens de entrada de una petición del chat, estimados por caracteres antes de enviarla.

    Cuenta el prompt de sistema, las herramientas, el historial, el mensaje y
    los resultados de las iteraciones anteriores. Las respuestas del modelo que
    vuelven (``ModelTurn``) no se pueden leer fuera del adaptador: se cuentan
    con los tokens de salida que informó la API al generarlas
    (``previous_outputs``), que es lo que miden.
    """
    tools = json.dumps(
        [
            {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
            for t in request.tools
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    chars = len(request.system.text) + len(tools) + len(request.message.text)
    chars += sum(len(turn.text.text) for turn in request.history)
    chars += sum(len(result.content.text) for step in request.steps for result in step.results)
    estimated = math.ceil(chars / RESERVATION_CHARS_PER_TOKEN) + REQUEST_OVERHEAD_TOKENS
    return estimated + previous_outputs


@dataclass(frozen=True, slots=True)
class AiUsagePolicy:
    """Cómo se cuenta el mes, y de dónde salen los límites (ADR-028, RF-SA-03).

    Los límites y los pesos se leen en cada petición de ``platform_settings`` y
    de la cuenta. ``fixed_limits`` los sustituye en pruebas y en el arnés de
    evaluación, que mide sin esos ajustes.
    """

    fixed_limits: AiLimits | None = None
    # Mes natural en la hora de España (provisional, ADR-028 «Inicio del mes»).
    zone: tzinfo = field(default=SPAIN_TIMEZONE)
    pending_ttl: timedelta = PENDING_TTL

    async def limits(self, uow: UnitOfWork, group: "UsageGroup") -> AiLimits:
        """Los de la cuenta que paga, que deja fijada."""
        if self.fixed_limits is not None:
            return self.fixed_limits
        await uow.set_tenant(group.root)
        return await uow.ai_usage.limits()


@dataclass(frozen=True, slots=True)
class UsageGroup:
    """Las cuentas que comparten un límite: la cuenta y su espacio de demostración.

    ``root`` es la cuenta cuyo límite cuenta (y cuya fila se bloquea);
    ``members``, la cuenta y su espacio, exista o no (sin espacio, suma 0).
    """

    root: TenantId
    members: tuple[TenantId, ...]


async def usage_group(uow: UnitOfWork, tenant_id: TenantId) -> UsageGroup:
    """El grupo de ``tenant_id``. Deja fijada la cuenta ``tenant_id``.

    La fila de la cuenta se ve con ella fijada (RLS). Un espacio de
    demostración la lleva a su cuenta padre; el id del espacio de una cuenta se
    deriva del suyo (``demo_tenant_id``), sin leer nada más.
    """
    await uow.set_tenant(tenant_id)
    tenant = await uow.accounts.get_tenant(tenant_id)
    root = tenant_id
    if tenant is not None and tenant.kind is TenantKind.DEMO and tenant.parent_tenant_id:
        root = tenant.parent_tenant_id
    return UsageGroup(root=root, members=(root, demo_tenant_id(root)))


async def group_totals(
    uow: UnitOfWork, group: UsageGroup, start: datetime, *, pending_since: datetime
) -> AiUsageTotals:
    """El uso del grupo desde ``start``: cada cuenta con la suya fijada, como exige RLS.

    Deja fijada la última del grupo: quien escriba después fija la suya.
    """
    consumed = TokenCount()
    reserved = 0
    for member in group.members:
        await uow.set_tenant(member)
        totals = await uow.ai_usage.totals_since(start, pending_since=pending_since)
        consumed += totals.consumed
        reserved += totals.reserved
    return AiUsageTotals(consumed=consumed, reserved=reserved)


# Lo que reserva una petición: tokens ya ponderados, o cómo contarlos con los pesos de ahora.
type Reservation = int | Callable[[CostWeights], int]


class AiUsageMeter:
    """Comprueba la configuración y el límite, reserva y registra el uso de IA de una cuenta.

    ``settings`` es la misma configuración que lee el adaptador del modelo.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        policy: AiUsagePolicy,
        settings: AiSettingsPort,
        *,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._policy = policy
        self._settings = settings
        self._new_id = new_id

    def bind(
        self,
        llm: StructuredLlmPort,
        tenant_id: TenantId,
        *,
        document_id: SourceDocumentId | None = None,
    ) -> "MeteredStructuredLlm":
        """El modelo ``llm`` con el uso contado en la cuenta ``tenant_id``."""
        return MeteredStructuredLlm(llm, self, tenant_id, document_id)

    def bind_chat(self, llm: LlmPort, tenant_id: TenantId, *, agent_run_id: AgentRunId) -> LlmPort:
        """El chat ``llm`` con el uso contado en la cuenta y en el turno ``agent_run_id``."""
        return MeteredLlm(llm, self, tenant_id, agent_run_id)

    async def check_admission(self, tenant_id: TenantId, route: LlmRoute) -> None:
        """Lanza lo mismo que ``reserve`` si ahora no cabría una petición, sin reservar nada.

        Sin bloquear la fila de la cuenta: es una lectura previa, para no
        empezar un turno que no podrá llamar al modelo. La barrera sigue
        siendo ``reserve``.
        """
        if await self._settings.for_route(route) is None:
            raise LlmNotConfiguredError(NOT_CONFIGURED_MESSAGE)
        now = self._clock.now()
        start = usage_month_start(now, self._policy.zone)
        pending_since = now - self._policy.pending_ttl
        period_end = usage_month_end(now, self._policy.zone)
        async with self._uow_factory() as uow:
            group = await usage_group(uow, tenant_id)
            await self._check_limits(uow, group, route, start, pending_since, period_end)

    async def _check_limits(
        self,
        uow: UnitOfWork,
        group: UsageGroup,
        route: LlmRoute,
        start: datetime,
        pending_since: datetime,
        period_end: datetime,
    ) -> CostWeights:
        """El límite de la cuenta y el tope global, en la transacción de ``uow``.

        Da los pesos con los que ha contado, para reservar con los mismos.
        """
        limits = await self._policy.limits(uow, group)
        totals = await group_totals(uow, group, start, pending_since=pending_since)
        if not limits.account.admits(
            consumed=totals.consumed.weighted(limits.weights), reserved=totals.reserved
        ):
            raise LlmLimitReachedError(LIMIT_REACHED_MESSAGE, period_end=period_end)
        if limits.platform is not None:
            platform = await uow.ai_usage.global_totals_since(start, pending_since=pending_since)
            if not limits.platform.admits(
                consumed=platform.consumed.weighted(limits.weights), reserved=platform.reserved
            ):
                # Sin la cuenta ni cifras: es una alerta de la plataforma (ADR-028).
                _log.warning("uso_de_ia_tope_global_alcanzado ruta=%s", route.value)
                raise GlobalLimitReachedError(GLOBAL_LIMIT_REACHED_MESSAGE, period_end=period_end)
        return limits.weights

    async def reserve(
        self,
        tenant_id: TenantId,
        route: LlmRoute,
        *,
        reserved_tokens: Reservation,
        document_id: SourceDocumentId | None,
        agent_run_id: AgentRunId | None = None,
    ) -> UUID:
        """Da de alta la petición si cabe en el límite; si no, ``LlmLimitReachedError``.

        Antes, sin tocar la base de datos de la cuenta: si la ruta no tiene
        modelo, ``LlmNotConfiguredError`` y no se reserva nada.
        """
        if await self._settings.for_route(route) is None:
            raise LlmNotConfiguredError(NOT_CONFIGURED_MESSAGE)
        now = self._clock.now()
        start = usage_month_start(now, self._policy.zone)
        pending_since = now - self._policy.pending_ttl
        period_end = usage_month_end(now, self._policy.zone)
        async with self._uow_factory() as uow:
            group = await usage_group(uow, tenant_id)
            # La fila de la cuenta padre: la cuenta y su espacio se esperan entre sí.
            await uow.set_tenant(group.root)
            await uow.ai_usage.lock_account()
            weights = await self._check_limits(uow, group, route, start, pending_since, period_end)
            await uow.set_tenant(tenant_id)
            entry = AiUsageEntry(
                id=self._new_id(),
                tenant_id=tenant_id,
                route=route,
                source_document_id=document_id,
                reserved_tokens=(
                    reserved_tokens(weights) if callable(reserved_tokens) else reserved_tokens
                ),
                started_at=now,
                agent_run_id=agent_run_id,
            )
            await uow.ai_usage.add(entry)
            await uow.commit()
        return entry.id

    async def settle(
        self,
        tenant_id: TenantId,
        entry_id: UUID,
        *,
        status: AiUsageStatus,
        model: str | None,
        usage: LlmUsage | None,
    ) -> None:
        """Cierra la petición con los tokens que informa la API (ninguno si no respondió)."""
        tokens = TokenCount() if usage is None else _tokens(usage)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.ai_usage.settle(
                entry_id,
                status=status,
                model=model,
                tokens=tokens,
                finished_at=self._clock.now(),
            )
            await uow.commit()


class MeteredStructuredLlm:
    """``StructuredLlmPort`` que cuenta cada petición en la cuenta y respeta su límite."""

    def __init__(
        self,
        llm: StructuredLlmPort,
        meter: AiUsageMeter,
        tenant_id: TenantId,
        document_id: SourceDocumentId | None,
    ) -> None:
        self._llm = llm
        self._meter = meter
        self._tenant_id = tenant_id
        self._document_id = document_id

    def __repr__(self) -> str:
        return f"MeteredStructuredLlm(tenant_id={self._tenant_id})"

    async def generate[T: BaseModel](self, request: StructuredRequest[T]) -> StructuredReply[T]:
        entry_id = await self._meter.reserve(
            self._tenant_id,
            request.route,
            reserved_tokens=lambda weights: reserved_tokens(request, weights),
            document_id=self._document_id,
        )
        try:
            reply = await self._llm.generate(request)
        except LlmAnsweredError as error:
            await self._settle(entry_id, AiUsageStatus.FAILED, error.model, error.usage)
            raise
        except BaseException:
            # También ante la cancelación: si salta el tope de la ingesta
            # (``CancelledError``) a mitad de la llamada, la entrada no se queda
            # pendiente. Se cierra sin tokens, porque la API no llegó a
            # informarlos, y la cancelación sigue su curso.
            await self._settle(entry_id, AiUsageStatus.FAILED, None, None)
            raise
        await self._settle(entry_id, AiUsageStatus.COMPLETED, reply.model, reply.usage)
        return reply

    async def _settle(
        self, entry_id: UUID, status: AiUsageStatus, model: str | None, usage: LlmUsage | None
    ) -> None:
        # Protegida de una cancelación que llegue mientras se escribe: la
        # escritura termina aunque quien espera se vaya. Se guarda la tarea
        # hasta que acaba para que no la recoja el recolector de basura.
        task = asyncio.ensure_future(
            self._meter.settle(self._tenant_id, entry_id, status=status, model=model, usage=usage)
        )
        _SETTLING.add(task)
        task.add_done_callback(_SETTLING.discard)
        await asyncio.shield(task)


class MeteredLlm:
    """``LlmPort`` que cuenta cada petición del chat en la cuenta y en su turno (ADR-028).

    Uno por turno del agente: recuerda la salida de cada respuesta para
    estimar la entrada de la siguiente, que la lleva de vuelta. Comprueba el
    límite antes de cada petición, no solo de la primera: un turno largo
    también se para si la cuenta lo agota a mitad. Lo ya emitido no se
    corta (ADR-028, «Petición en curso»).
    """

    def __init__(
        self, llm: LlmPort, meter: AiUsageMeter, tenant_id: TenantId, agent_run_id: AgentRunId
    ) -> None:
        self._llm = llm
        self._meter = meter
        self._tenant_id = tenant_id
        self._agent_run_id = agent_run_id
        self._previous_outputs = 0
        self._previous_steps = 0

    def __repr__(self) -> str:
        return f"MeteredLlm(tenant_id={self._tenant_id}, agent_run_id={self._agent_run_id})"

    async def is_available(self) -> bool:
        return await self._llm.is_available()

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        unseen = max(len(request.steps) - self._previous_steps, 0)
        estimated = estimated_chat_input_tokens(
            request, self._previous_outputs + unseen * MODEL_TURN_FALLBACK_TOKENS
        )
        entry_id = await self._meter.reserve(
            self._tenant_id,
            request.route,
            reserved_tokens=lambda weights: weights.cost(
                input_tokens=estimated, output_tokens=request.max_output_tokens
            ),
            document_id=None,
            agent_run_id=self._agent_run_id,
        )
        reported: UsageReported | None = None
        text_length = 0
        try:
            async for event in self._llm.stream_chat(request):
                if isinstance(event, UsageReported):
                    reported = event
                elif isinstance(event, TextDelta):
                    text_length += len(event.text)
                yield event
        except LlmAnsweredError as error:
            usage = error.usage or (reported.usage if reported else None)
            model = error.model or (reported.model if reported else None)
            await self._settle(entry_id, AiUsageStatus.FAILED, model, usage)
            raise
        except BaseException:
            # Corte a mitad, error de la API o el cliente que se va («Parar»): la
            # entrada ya se ha gastado, y la salida, al menos la emitida.
            await self._settle(
                entry_id,
                AiUsageStatus.FAILED,
                reported.model if reported else None,
                _cut_usage(reported, text_length) if reported else None,
            )
            raise
        await self._settle(
            entry_id,
            AiUsageStatus.COMPLETED,
            reported.model if reported else None,
            reported.usage if reported else None,
        )
        if reported is not None:
            self._previous_outputs += reported.usage.output_tokens
        self._previous_steps = len(request.steps) + 1

    async def _settle(
        self, entry_id: UUID, status: AiUsageStatus, model: str | None, usage: LlmUsage | None
    ) -> None:
        task = asyncio.ensure_future(
            self._meter.settle(self._tenant_id, entry_id, status=status, model=model, usage=usage)
        )
        _SETTLING.add(task)
        task.add_done_callback(_SETTLING.discard)
        await asyncio.shield(task)


class MeteredInterpreter:
    """``DocumentInterpreterPort`` que interpreta cada documento con el modelo medido de su cuenta.

    La petición estructurada no lleva la cuenta: el intérprete trabaja con un
    documento y su texto. Por eso, para cada documento, se monta el intérprete
    con el modelo decorado para la cuenta y el documento de la tarea. El
    intérprete no cambia ni sabe que lo cuentan.
    """

    def __init__(
        self,
        llm: StructuredLlmPort,
        meter: AiUsageMeter,
        build: Callable[[StructuredLlmPort], DocumentInterpreterPort],
    ) -> None:
        self._llm = llm
        self._meter = meter
        self._build = build

    async def interpret(
        self, document: SourceDocument, text: DocumentText
    ) -> Interpretation | None:
        llm = self._meter.bind(self._llm, document.tenant_id, document_id=document.id)
        return await self._build(llm).interpret(document, text)


def _cut_usage(reported: UsageReported, text_length: int) -> LlmUsage:
    """Lo gastado en una respuesta cortada, cuya salida la API solo informa al final (S15-01).

    Se estima por el texto emitido, con el factor prudente de la reserva: el
    pensamiento del modelo también se paga y no se ve.
    """
    if reported.complete:
        return reported.usage
    emitted = math.ceil(text_length / RESERVATION_CHARS_PER_TOKEN)
    return replace(reported.usage, output_tokens=max(reported.usage.output_tokens, emitted))


def _tokens(usage: LlmUsage) -> TokenCount:
    return TokenCount(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_creation_input_tokens=usage.cache_creation_input_tokens,
        cache_read_input_tokens=usage.cache_read_input_tokens,
    )
