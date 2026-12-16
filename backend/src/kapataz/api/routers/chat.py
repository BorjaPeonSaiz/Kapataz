"""POST /api/chat: respuesta del asistente por SSE (RF-CO-01, RNF-04)."""

from typing import Final

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.chat import ChatRequest
from kapataz.api.sse import CHAT_EVENT_SCHEMA, SSE_HEADERS, SSE_MEDIA_TYPE, chat_events
from kapataz.domain.assistant.ids import ConversationId

router = APIRouter(tags=["chat"])

CHAT_PATH: Final = "/api/chat"
# Límites por cuenta (S6-04, ``ChatLimitsMiddleware``). Un turno a la vez: la
# SPA no envía otro hasta que termina el anterior, así que solo lo nota quien
# tiene el chat abierto en dos pestañas. 10 turnos por minuto: más de lo que
# escribe una persona (cada turno tarda segundos), pero corta un bucle.
MAX_CONCURRENT_CHATS_PER_ACCOUNT: Final = 1
MAX_CHATS_PER_WINDOW: Final = 10
CHAT_RATE_WINDOW_SECONDS: Final = 60.0
# Lo que se pide esperar con un turno de la cuenta aún en curso.
CHAT_BUSY_RETRY_SECONDS: Final = 5

_SSE_DESCRIPTION = (
    'Stream `text/event-stream`. Primero `conversation` (`{"conversation_id": uuid}`); '
    'después, en el orden en que ocurren, `tool` (`{"tool": str}`) al empezar cada '
    "consulta del asistente (la primera respuesta visible), `step` (`ChatStepOut`: "
    "parámetros restituidos, con el cliente como entidad y nunca `c1`, filas y si falló) "
    "al terminarla, `proposal` (`PendingActionOut`: una propuesta que el usuario confirma o "
    "descarta en `/api/pending-actions`; como mucho una por turno, RN-04) y `token` "
    '(`{"text": str}`) con el texto. Al terminar el turno, '
    "`sources` (`ChatSourcesOut`: las entidades citadas, en orden y sin repetir; RF-CO-03), "
    "`usage` (`ChatUsageOut`: porcentaje del límite mensual de IA, aviso al 80 % y "
    "renovación; puede faltar) y `done` (`{}`). Si el asistente falla, `error` "
    "(`ChatErrorOut`, con `code` `limit_reached`, `unavailable` u `other`) en lugar de "
    "`done`. Sin panel de pasos al recargar: no hay ruta que lo reconstruya. Si la "
    "cuenta no tiene cupo o el asistente no está disponible, el flujo es solo ese "
    "`error`, sin `conversation`: el mensaje no se guarda."
)


@router.post(
    "/chat",
    summary="Envía un mensaje al asistente y recibe la respuesta en streaming",
    description=(
        f"Como mucho {MAX_CONCURRENT_CHATS_PER_ACCOUNT} turno en curso por cuenta y "
        f"{MAX_CHATS_PER_WINDOW} cada {CHAT_RATE_WINDOW_SECONDS:g} s: si no, 429 "
        "`/problemas/demasiadas-peticiones` con `Retry-After` (S6-04)."
    ),
    response_class=StreamingResponse,
    responses={
        200: {
            "description": _SSE_DESCRIPTION,
            "content": {SSE_MEDIA_TYPE: {"schema": CHAT_EVENT_SCHEMA}},
        },
        **problem_openapi_responses(401, 403, 404, 422, 429),
    },
)
async def chat(body: ChatRequest, user: CurrentUser, services: Services) -> StreamingResponse:
    conversation_id = None if body.conversation_id is None else ConversationId(body.conversation_id)
    events = await services.stream_chat_reply.start(user, body.message, conversation_id)
    return StreamingResponse(
        chat_events(events), media_type=SSE_MEDIA_TYPE, headers=dict(SSE_HEADERS)
    )
