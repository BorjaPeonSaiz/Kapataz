"""POST /api/chat: respuesta del asistente por SSE (RF-CO-01, RNF-04)."""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.chat import ChatRequest
from kapataz.api.sse import CHAT_EVENT_SCHEMA, SSE_HEADERS, SSE_MEDIA_TYPE, chat_events
from kapataz.domain.assistant.ids import ConversationId

router = APIRouter(tags=["chat"])

_SSE_DESCRIPTION = (
    'Stream `text/event-stream`. Primero `conversation` (`{"conversation_id": uuid}`); '
    'después, en el orden en que ocurren, `tool` (`{"tool": str}`) al empezar cada '
    "consulta del asistente (la primera respuesta visible), `step` (`ChatStepOut`: "
    "parámetros restituidos, con el cliente como entidad y nunca `c1`, filas y si falló) "
    'al terminarla, y `token` (`{"text": str}`) con el texto. Al terminar el turno, '
    "`sources` (`ChatSourcesOut`: las entidades citadas, en orden y sin repetir; RF-CO-03), "
    "`usage` (`ChatUsageOut`: porcentaje del límite mensual de IA, aviso al 80 % y "
    "renovación; puede faltar) y `done` (`{}`). Si el asistente falla, `error` "
    "(`ChatErrorOut`, con `code` `limit_reached`, `unavailable` u `other`) en lugar de "
    "`done`. Sin panel de pasos al recargar: no hay ruta que lo reconstruya."
)


@router.post(
    "/chat",
    summary="Envía un mensaje al asistente y recibe la respuesta en streaming",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": _SSE_DESCRIPTION,
            "content": {SSE_MEDIA_TYPE: {"schema": CHAT_EVENT_SCHEMA}},
        },
        **problem_openapi_responses(401, 403, 404, 422),
    },
)
async def chat(body: ChatRequest, user: CurrentUser, services: Services) -> StreamingResponse:
    conversation_id = None if body.conversation_id is None else ConversationId(body.conversation_id)
    events = await services.stream_chat_reply.start(user, body.message, conversation_id)
    return StreamingResponse(
        chat_events(events), media_type=SSE_MEDIA_TYPE, headers=dict(SSE_HEADERS)
    )
