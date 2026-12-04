"""Server-Sent Events: el chat (``token``, ``done``, ``error``) y el progreso de la ingesta.

Progreso de la ingesta (ADR-026): ``ready`` al quedar suscrito, ``document``
por cada documento que cambia de estado (solo identificadores y estado),
``resync`` si hay que releer el listado y un comentario ``: ping`` como latido.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import structlog

from kapataz.api.schemas.document_mapping import progress_out
from kapataz.application.ports.documents import DocumentProgress
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pseudonymizer import PseudonymizationError
from kapataz.application.ports.structured_llm import LlmAnsweredError, LlmRequestError
from kapataz.application.use_cases.documents.watch_document_progress import (
    ProgressEvent,
    ProgressHeartbeat,
    ProgressReady,
    ProgressResync,
)

SSE_MEDIA_TYPE = "text/event-stream"
# no-cache y X-Accel-Buffering: no para que ningún proxy acumule el stream (ADR-014).
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
ASSISTANT_UNAVAILABLE = "El asistente no está disponible ahora. Inténtalo más tarde."
# Espera del navegador antes de reconectar cuando el servidor cierra el flujo.
PROGRESS_RETRY_MS = 3000
HEARTBEAT_COMMENT = ": ping\n\n"

_log = structlog.get_logger(__name__)

# Lo que puede fallar en el chat sin ser un error nuestro: el modelo no responde,
# rehúsa, corta la respuesta o rechaza la petición, o la seudonimización falla
# (y no se envía nada, RN-11). Los eventos SSE propios de cada caso llegan en la
# fase 2.2 del Bloque 6.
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


CHAT_EVENT_SCHEMA = sse_event_schema(
    {
        "token": {
            "type": "object",
            "required": ["text"],
            "properties": {"text": {"type": "string"}},
            "additionalProperties": False,
        },
        "done": EMPTY_EVENT_DATA,
        "error": {
            "type": "object",
            "required": ["detail"],
            "properties": {"detail": {"type": "string"}},
            "additionalProperties": False,
        },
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


async def chat_events(chunks: AsyncIterator[str]) -> AsyncIterator[str]:
    try:
        async for text in chunks:
            yield format_event("token", {"text": text})
    except _ASSISTANT_ERRORS as error:
        # Errores tipados: sus mensajes no llevan contenido, pero tampoco se registran.
        _log.warning("llm_no_disponible", tipo=type(error).__name__)
        yield format_event("error", {"detail": ASSISTANT_UNAVAILABLE})
        return
    except Exception:  # noqa: BLE001 - se registra y se avisa con un evento error
        # El stream ya empezó con 200: el fallo solo puede llegar como evento.
        _log.exception("chat_fallido")
        yield format_event("error", {"detail": ASSISTANT_UNAVAILABLE})
        return
    yield format_event("done", {})


async def progress_events(events: AsyncIterator[ProgressEvent]) -> AsyncIterator[str]:
    """Traduce los eventos del progreso a SSE. Si falla, se registra y se cierra el flujo.

    El navegador vuelve a conectar solo (``retry``) y relee el listado al
    recibir ``ready``: no hace falta un evento de error.
    """
    try:
        async for event in events:
            yield _progress_event(event)
    except Exception:  # noqa: BLE001 - el flujo ya empezó con 200
        _log.exception("progreso_fallido")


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
