"""Esquemas de las conversaciones del chat. Llevan texto real de la cuenta: nunca se registran."""

from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.api.schemas.cursor import cursor_instant, decode_cursor, encode_cursor
from kapataz.application.ports.agent import ConversationCursor
from kapataz.application.use_cases.conversations import ConversationPage, ReopenedConversation
from kapataz.domain.assistant.ids import ConversationId

MAX_TITLE_LENGTH: Final = 120


class ConversationSummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    title: str = Field(description="El principio de su primer mensaje, en una línea.")
    last_message_at: datetime


class ConversationPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ConversationSummaryOut]
    next_cursor: str | None = Field(description="`null` en la última página.")


class ConversationMessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    text: str = Field(description="Vacío si del turno solo quedó su propuesta.")
    proposal_id: UUID | None = Field(
        description="La propuesta de ese turno. Lo que lleva, en `/api/pending-actions`."
    )
    had_detail: bool = Field(
        description="El turno usó consultas. Sus pasos y sus fuentes no se guardan."
    )


class ConversationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    messages: list[ConversationMessageOut] = Field(
        description="Del más antiguo al más reciente, solo los últimos."
    )
    truncated: bool = Field(description="Tiene mensajes más antiguos que no van aquí.")


def conversation_page_out(page: ConversationPage) -> ConversationPageOut:
    return ConversationPageOut(
        items=[
            ConversationSummaryOut(
                id=item.id, title=_title(item.opening), last_message_at=item.last_message_at
            )
            for item in page.items
        ],
        next_cursor=None if page.next_cursor is None else _cursor_text(page.next_cursor),
    )


def conversation_out(conversation: ReopenedConversation) -> ConversationOut:
    return ConversationOut(
        id=conversation.id,
        messages=[
            ConversationMessageOut(
                role=message.role.value,
                text=message.text,
                proposal_id=message.proposal_id,
                had_detail=message.had_detail,
            )
            for message in conversation.messages
        ],
        truncated=conversation.truncated,
    )


def cursor_in(text: str) -> ConversationCursor:
    def build(parts: list[str]) -> ConversationCursor:
        at, conversation_id = parts
        return ConversationCursor(cursor_instant(at), ConversationId(UUID(conversation_id)))

    return decode_cursor(text, build)


def _cursor_text(cursor: ConversationCursor) -> str:
    return encode_cursor(cursor.last_message_at.isoformat(), str(cursor.id))


def _title(opening: str) -> str:
    line = " ".join(opening.split())
    return line if len(line) <= MAX_TITLE_LENGTH else f"{line[: MAX_TITLE_LENGTH - 1].rstrip()}…"
