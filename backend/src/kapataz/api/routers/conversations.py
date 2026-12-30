"""/api/conversations: las conversaciones del chat, para reabrirlas o borrarlas (K21)."""

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Query

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.conversations import (
    ConversationOut,
    ConversationPageOut,
    conversation_out,
    conversation_page_out,
    cursor_in,
)
from kapataz.application.use_cases.conversations import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    MAX_SHOWN_MESSAGES,
)
from kapataz.application.use_cases.purge_expired_conversations import CONVERSATION_RETENTION
from kapataz.domain.assistant.ids import ConversationId

router = APIRouter(prefix="/conversations", tags=["chat"])

_NOT_FOUND = (
    "404 `/problemas/conversacion-no-encontrada`: no existe, ha vencido, o es de otra cuenta, de "
    "otro espacio o de otro usuario."
)


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


@router.get(
    "",
    response_model=ConversationPageOut,
    summary="Las conversaciones del chat, de la más reciente a la más antigua",
    description=(
        f"Las de los últimos {CONVERSATION_RETENTION.days} días, solo las del usuario en el "
        "espacio de la sesión. 422 `/problemas/cursor-no-valido`."
    ),
    responses=problem_openapi_responses(401, 422),
)
async def list_conversations(
    user: CurrentUser,
    services: Services,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> ConversationPageOut:
    _bind("list_conversations")
    page = await services.list_conversations.execute(
        user, after=None if cursor is None else cursor_in(cursor), limit=limit
    )
    return conversation_page_out(page)


@router.get(
    "/{conversation_id}",
    response_model=ConversationOut,
    summary="Los mensajes de una conversación, para reabrirla",
    description=(
        f"Los {MAX_SHOWN_MESSAGES} últimos. Una respuesta que se cortó a medias no se guardó. "
        f"{_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_conversation(
    conversation_id: UUID, user: CurrentUser, services: Services
) -> ConversationOut:
    _bind("get_conversation")
    found = await services.get_conversation.execute(user, ConversationId(conversation_id))
    return conversation_out(found)


@router.delete(
    "/{conversation_id}",
    status_code=204,
    summary="Borra una conversación, con sus mensajes y sus propuestas",
    description=(
        "Lo que se creó al confirmar una propuesta (un presupuesto, un cobro) se queda. "
        f"{_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def delete_conversation(conversation_id: UUID, user: CurrentUser, services: Services) -> None:
    _bind("delete_conversation")
    await services.delete_conversation.execute(user, ConversationId(conversation_id))
