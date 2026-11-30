"""Contabilidad y límite del uso de IA de cada cuenta (ADR-028, RF-UC-01, RF-UC-02, LLM10).

``MeteredStructuredLlm`` decora ``StructuredLlmPort`` para una cuenta (y, en
la ingesta, un documento). Cada petición:

0. **Comprueba que la ruta tiene modelo y ``effort``** (``AiSettingsPort``).
   Si el superadministrador no los ha fijado, lanza ``LlmNotConfiguredError``
   sin reservar: no queda en ``ai_usage`` una fila fallida con 0 tokens de
   una petición que nunca pudo salir.
1. **Comprueba el límite antes de enviar nada** y reserva, en una transacción
   con el uso de la cuenta bloqueado: lo consumido en el mes más lo reservado
   por las peticiones en curso tiene que quedar por debajo del límite. Si no,
   lanza ``LlmLimitReachedError`` sin llamar a Claude; la ingesta deja el
   documento en ``ai_limit_reached``. La reserva es la entrada estimada más el
   tope de salida de la petición (``reserved_tokens``): dos tareas de la misma
   cuenta cerca del límite no pasan las dos.
2. **Llama al modelo** con la transacción ya cerrada: la respuesta tarda.
3. **Registra lo gastado** en otra transacción: los tokens que informa la
   API, también cuando la respuesta no sirve (``LlmAnsweredError``). Si la
   petición falla sin respuesta o se cancela (el tope de tiempo de la
   ingesta), se cierra sin tokens.

Si el proceso muere entre 1 y 3, la reserva deja de contar pasado
``pending_ttl``.

Nada de la petición ni de la respuesta se guarda: solo la cuenta, el
documento, la ruta, el modelo, los tokens y las horas (``ai_usage``).
"""

import asyncio
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta, tzinfo
from typing import Final
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from kapataz.application.interpretation.schemas import output_json_schema
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.ingestion import DocumentInterpreterPort, Interpretation
from kapataz.application.ports.pdf import DocumentText
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.structured_llm import (
    AiSettingsPort,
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
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import MonthlyTokenLimit, TokenCount, usage_month_start
from kapataz.domain.clock import Clock
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument

# Mes natural en la hora de España (provisional, ADR-028 «Inicio del mes»).
USAGE_TIMEZONE: Final = ZoneInfo("Europe/Madrid")
# Más que lo que puede durar una petición con sus reintentos (90 s por intento
# y dos reintentos en ClaudeStructuredLlm): una reserva más vieja es de un
# proceso que murió sin cerrarla.
PENDING_TTL: Final = timedelta(minutes=10)

LIMIT_REACHED_MESSAGE: Final = "La cuenta ha agotado su límite mensual de uso de IA."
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


def reserved_tokens[T: BaseModel](request: StructuredRequest[T]) -> int:
    """Lo que reserva una petición en curso: su entrada estimada más su tope de salida."""
    return estimated_input_tokens(request) + request.max_output_tokens


@dataclass(frozen=True, slots=True)
class AiUsagePolicy:
    """Límite mensual de cada cuenta y cómo se cuenta (el valor sale de la configuración)."""

    limit: MonthlyTokenLimit
    zone: tzinfo = field(default=USAGE_TIMEZONE)
    pending_ttl: timedelta = PENDING_TTL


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

    async def reserve(
        self,
        tenant_id: TenantId,
        route: LlmRoute,
        *,
        reserved_tokens: int,
        document_id: SourceDocumentId | None,
    ) -> UUID:
        """Da de alta la petición si cabe en el límite; si no, ``LlmLimitReachedError``.

        Antes, sin tocar la base de datos de la cuenta: si la ruta no tiene
        modelo, ``LlmNotConfiguredError`` y no se reserva nada.
        """
        if await self._settings.for_route(route) is None:
            raise LlmNotConfiguredError(NOT_CONFIGURED_MESSAGE)
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.ai_usage.lock_account()
            totals = await uow.ai_usage.totals_since(
                usage_month_start(now, self._policy.zone),
                pending_since=now - self._policy.pending_ttl,
            )
            if not self._policy.limit.admits(
                consumed=totals.consumed.counted, reserved=totals.reserved
            ):
                raise LlmLimitReachedError(LIMIT_REACHED_MESSAGE)
            entry = AiUsageEntry(
                id=self._new_id(),
                tenant_id=tenant_id,
                route=route,
                source_document_id=document_id,
                reserved_tokens=reserved_tokens,
                started_at=now,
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
            reserved_tokens=reserved_tokens(request),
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


def _tokens(usage: LlmUsage) -> TokenCount:
    return TokenCount(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_creation_input_tokens=usage.cache_creation_input_tokens,
        cache_read_input_tokens=usage.cache_read_input_tokens,
    )
