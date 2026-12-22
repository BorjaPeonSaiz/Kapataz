"""Server-Sent Events: el chat y el progreso de la ingesta.

Chat (RF-CO-01, RNF-04), en este orden:

- ``conversation``: el id de la conversación, al empezar el turno;
- ``tool``: el nombre de la herramienta, al empezar a consultarla (la primera
  respuesta visible si el turno empieza por ahí); ``step``, al terminarla, con
  sus parámetros restituidos, sus filas y si falló (RF-CO-07, ``ChatStepOut``);
- ``proposal``: el asistente ha preparado una propuesta de escritura (RF-PR-03,
  ADR-018), con lo que enseña su tarjeta (``PendingActionOut``);
- ``token``: cada trozo del texto, ya restituido y con las cifras comprobadas;
- al terminar: ``sources`` (RF-CO-03, ``ChatSourcesOut``), ``usage`` (ADR-028,
  ``ChatUsageOut``; falta si no se pudo leer) y ``done``;
- o, si falla, ``error`` con su código (``ChatErrorOut``) en lugar de ``done``.

``step``, ``proposal`` y ``sources`` llevan datos reales de la cuenta (nombres, números):
solo van al usuario de la sesión, nunca a los logs.

Progreso de la ingesta (ADR-026): ``ready`` al quedar suscrito, ``document``
por cada documento que cambia de estado (solo identificadores y estado),
``resync`` si hay que releer el listado y un comentario ``: ping`` como latido.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import structlog
from pydantic import BaseModel

from kapataz.api.schemas.chat import (
    ChatErrorCode,
    ChatErrorOut,
    ChatSourcesOut,
    ChatStepOut,
    ChatUsageOut,
    sources_out,
    step_out,
    usage_out,
)
from kapataz.api.schemas.document_mapping import progress_out
from kapataz.api.schemas.pending_action_mapping import pending_action_out
from kapataz.api.schemas.pending_actions import PendingActionOut
from kapataz.application.agent.events import (
    AgentEvent,
    AnswerText,
    ProposalCreated,
    ToolStepDone,
    ToolUsed,
    TurnFinished,
    TurnStarted,
)
from kapataz.application.ai_usage.monthly_usage import UsageStatus
from kapataz.application.ports.documents import DocumentProgress
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pseudonymizer import PseudonymizationError
from kapataz.application.ports.structured_llm import (
    GlobalLimitReachedError,
    LlmAnsweredError,
    LlmLimitReachedError,
    LlmRequestError,
)
from kapataz.application.use_cases.documents.watch_document_progress import (
    ProgressEvent,
    ProgressHeartbeat,
    ProgressReady,
    ProgressResync,
)
from kapataz.application.use_cases.pending_actions.get_pending_action import PendingActionView
from kapataz.infrastructure.logging.exception_summary import exception_summary

SSE_MEDIA_TYPE = "text/event-stream"
# no-store: los eventos llevan datos de la cuenta y no se guardan en ninguna caché,
# ni la del navegador (S6-10). X-Accel-Buffering: no, para que ningún proxy
# acumule el stream (ADR-014).
SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
ASSISTANT_UNAVAILABLE = "El asistente no está disponible ahora. Inténtalo más tarde."
ASSISTANT_LIMIT_REACHED = (
    "Has llegado al límite de uso del asistente de este mes. Lo que no usa IA sigue funcionando."
)
ASSISTANT_FAILED = "Algo ha fallado al responder. Inténtalo de nuevo."
# Espera del navegador antes de reconectar cuando el servidor cierra el flujo.
PROGRESS_RETRY_MS = 3000
HEARTBEAT_COMMENT = ": ping\n\n"

_log = structlog.get_logger(__name__)

# Lo que puede fallar en el chat sin ser un error nuestro: el modelo no responde,
# rehúsa, corta la respuesta o rechaza la petición, o la seudonimización falla
# (y no se envía nada, RN-11). El límite de uso de la cuenta tiene su propio
# mensaje (ADR-028); el tope global de la plataforma, no: es ``unavailable``.
_ASSISTANT_ERRORS = (LlmUnavailableError, LlmAnsweredError, LlmRequestError, PseudonymizationError)


EMPTY_EVENT_DATA: dict[str, Any] = {"type": "object", "maxProperties": 0}


def sse_event_schema(events: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Esquema OpenAPI de un evento del flujo, uno por nombre de evento.

    En OpenAPI 3.1, el ``schema`` de ``text/event-stream`` describe cada evento
    (``event``, ``data``, ``id``, ``retry``), no el flujo entero. ``data`` lleva
    JSON en una línea (``format_event``); su forma va en ``contentSchema``.
    schemathesis valida así cada evento de la respuesta (prueba de contrato).
    """
    return {
        "oneOf": [
            {
                "type": "object",
                "required": ["event", "data"],
                "properties": {
                    "event": {"const": name},
                    "data": {
                        "type": "string",
                        "contentMediaType": "application/json",
                        "contentSchema": payload,
                    },
                    "retry": {"type": "integer", "minimum": 0},
                },
            }
            for name, payload in events.items()
        ]
    }


def inline_schema(model: type[BaseModel]) -> dict[str, Any]:
    """El esquema JSON de ``model`` sin ``$ref``: sus definiciones, copiadas en su sitio.

    schemathesis no resuelve un ``$ref`` dentro del ``contentSchema`` de un
    evento y daría por bueno cualquier dato: el esquema del flujo va entero.
    Los mismos modelos se publican además en ``components/schemas`` (``app.py``)
    para que el frontend los tipe.
    """
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:  # noqa: ANN401 - JSON
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                return resolve(definitions[ref.removeprefix("#/$defs/")])
            return {key: resolve(value) for key, value in node.items()}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    inlined: dict[str, Any] = resolve(schema)
    return inlined


CHAT_EVENT_SCHEMA = sse_event_schema(
    {
        "conversation": {
            "type": "object",
            "required": ["conversation_id"],
            "properties": {"conversation_id": {"type": "string", "format": "uuid"}},
            "additionalProperties": False,
        },
        "tool": {
            "type": "object",
            "required": ["tool"],
            "properties": {"tool": {"type": "string"}},
            "additionalProperties": False,
        },
        "step": inline_schema(ChatStepOut),
        "proposal": inline_schema(PendingActionOut),
        "token": {
            "type": "object",
            "required": ["text"],
            "properties": {"text": {"type": "string"}},
            "additionalProperties": False,
        },
        "sources": inline_schema(ChatSourcesOut),
        "usage": inline_schema(ChatUsageOut),
        "done": EMPTY_EVENT_DATA,
        "error": inline_schema(ChatErrorOut),
    }
)
PROGRESS_EVENT_SCHEMA = sse_event_schema(
    {
        "ready": EMPTY_EVENT_DATA,
        "document": {"$ref": "#/components/schemas/DocumentProgressOut"},
        "resync": EMPTY_EVENT_DATA,
    }
)


def format_event(event: str, data: dict[str, Any]) -> str:
    # json.dumps no emite saltos de línea, así que el campo data ocupa una sola línea.
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def chat_events(events: AsyncIterator[AgentEvent]) -> AsyncIterator[str]:
    try:
        async for event in events:
            if (formatted := _chat_event(event)) is not None:
                yield formatted
    except GlobalLimitReachedError:
        # El usuario no ha gastado su límite: para él, el asistente no está
        # disponible (ADR-028; Borja, 08/12/2026). Sin cuenta ni cifras.
        _log.warning("llm_tope_global")
        yield _error_event("unavailable", ASSISTANT_UNAVAILABLE)
        return
    except LlmLimitReachedError as error:
        _log.info("llm_limite_de_la_cuenta")
        yield _error_event("limit_reached", ASSISTANT_LIMIT_REACHED, error)
        return
    except _ASSISTANT_ERRORS as error:
        # Errores tipados: sus mensajes no llevan contenido, pero tampoco se registran.
        _log.warning("llm_no_disponible", tipo=type(error).__name__)
        yield _error_event("unavailable", ASSISTANT_UNAVAILABLE)
        return
    except Exception as error:  # noqa: BLE001 - se registra y se avisa con un evento error
        # El stream ya empezó con 200: el fallo solo puede llegar como evento.
        # Sin el mensaje de la excepción, que puede citar el turno (S6-05).
        _log.error("chat_fallido", **exception_summary(error))
        yield _error_event("other", ASSISTANT_FAILED)
        return
    yield format_event("done", {})


def _error_event(
    code: ChatErrorCode, detail: str, limit: LlmLimitReachedError | None = None
) -> str:
    error = ChatErrorOut(
        code=code, detail=detail, period_end=None if limit is None else limit.period_end
    )
    return format_event("error", error.model_dump(mode="json", exclude_none=True))


def _chat_event(event: AgentEvent) -> str | None:  # noqa: PLR0911 - un caso por evento
    match event:
        case TurnStarted(conversation_id=conversation_id):
            return format_event("conversation", {"conversation_id": str(conversation_id)})
        case ToolUsed(tool=tool):
            return format_event("tool", {"tool": tool.value})
        case ToolStepDone():
            return format_event("step", step_out(event).model_dump(mode="json"))
        case ProposalCreated(action=action):
            view = PendingActionView(action)
            return format_event("proposal", pending_action_out(view).model_dump(mode="json"))
        case AnswerText(text=text):
            return format_event("token", {"text": text})
        case TurnFinished():
            return format_event("sources", sources_out(event).model_dump(mode="json"))
        case UsageStatus():
            return format_event("usage", usage_out(event).model_dump(mode="json"))


async def progress_events(events: AsyncIterator[ProgressEvent]) -> AsyncIterator[str]:
    """Traduce los eventos del progreso a SSE. Si falla, se registra y se cierra el flujo.

    El navegador vuelve a conectar solo (``retry``) y relee el listado al
    recibir ``ready``: no hace falta un evento de error.
    """
    try:
        async for event in events:
            yield _progress_event(event)
    except Exception as error:  # noqa: BLE001 - el flujo ya empezó con 200
        _log.error("progreso_fallido", **exception_summary(error))


def _progress_event(event: ProgressEvent) -> str:
    match event:
        case ProgressReady():
            return f"retry: {PROGRESS_RETRY_MS}\n" + format_event("ready", {})
        case ProgressHeartbeat():
            return HEARTBEAT_COMMENT
        case ProgressResync():
            return format_event("resync", {})
        case DocumentProgress():
            return format_event("document", progress_out(event).model_dump(mode="json"))
