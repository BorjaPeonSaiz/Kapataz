"""Esquemas del chat: la petición y los datos de los eventos SSE del turno.

Los datos de los eventos no son la respuesta de ninguna ruta, pero el
frontend los tipa: se publican en ``components/schemas`` (``api/app.py``) y el
esquema del flujo (``api/sse.py``) los cita. No exponen entidades del dominio
(ADR-002) y llevan datos reales de la cuenta del usuario de la sesión, así
que nunca se registran.
"""

from collections.abc import Mapping
from datetime import date, datetime
from typing import Final, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.application.agent.events import StepValue, ToolStepDone, TurnFinished
from kapataz.application.agent.references import EntityRef, RefKind
from kapataz.application.ai_usage.monthly_usage import UsageStatus
from kapataz.application.use_cases.stream_chat_reply import MAX_CHAT_MESSAGE_LENGTH


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_CHAT_MESSAGE_LENGTH)
    # Sin él, el mensaje abre una conversación nueva; el evento ``conversation`` da su id.
    conversation_id: UUID | None = None


EntityKindValue = Literal["customer", "document", "invoice", "quote", "supplier", "purchase"]
DocumentTypeValue = Literal["invoice", "quote", "delivery_note", "offer"]
QuoteStatusValue = Literal[
    "draft", "sent", "accepted", "rejected", "expired", "partially_invoiced", "invoiced"
]
ChatErrorCode = Literal["limit_reached", "unavailable", "other"]

ENTITY_KINDS: Final[Mapping[RefKind, EntityKindValue]] = {
    RefKind.CUSTOMER: "customer",
    RefKind.DOCUMENT: "document",
    RefKind.INVOICE: "invoice",
    RefKind.QUOTE: "quote",
    RefKind.SUPPLIER: "supplier",
    RefKind.PURCHASE: "purchase",
}


class ChatEntityOut(BaseModel):
    """Una entidad de la cuenta que ha usado el turno, con lo que ya se sabe de ella.

    Todo sale de lo que devolvieron las herramientas en el turno, sin otra
    consulta: lo que ninguna dijo va a null.
    """

    model_config = ConfigDict(extra="forbid")

    kind: EntityKindValue = Field(
        description="`document`: documento importado del histórico; `purchase`: compra. Los "
        "dos se enlazan a /documentos/{id}. `invoice`: factura emitida con la app; `quote`: "
        "presupuesto de la app; `customer`: cliente; `supplier`: proveedor."
    )
    id: UUID
    imported: bool = Field(description="Si es un documento importado del histórico.")
    document_type: DocumentTypeValue | None = Field(
        description="De un documento: factura o presupuesto; de una compra, también albarán "
        "(`delivery_note`) u oferta (`offer`). Null en un cliente o un proveedor."
    )
    number: str | None = Field(description="Número tal como consta en el documento.")
    issue_date: date | None
    customer_name: str | None = Field(
        description="De un cliente, su nombre; de un documento, el de su cliente."
    )
    supplier_name: str | None = Field(
        description="De un proveedor, su nombre; de una compra, el de su proveedor."
    )
    quote_status: QuoteStatusValue | None = Field(
        description="Estado del presupuesto de la app, si lo devolvió una herramienta."
    )


class ChatSourcesOut(BaseModel):
    """Evento `sources`: las entidades citadas en el turno, en orden y sin repetir (RF-CO-03)."""

    model_config = ConfigDict(extra="forbid")

    sources: list[ChatEntityOut]
    truncated: bool = Field(
        description="Alguna herramienta tenía más documentos de los que devolvió."
    )


type StepArgumentOut = ChatEntityOut | bool | int | str


class ChatStepOut(BaseModel):
    """Evento `step`: una consulta terminada, para «cómo lo he calculado» (RF-CO-07).

    Los parámetros son los que recibió la herramienta, con los datos reales:
    fechas ISO, valores de lista por su código, textos como los escribió el
    usuario y cada referencia a un cliente o a un proveedor como su entidad
    (nunca `c1`). Los vacíos no salen.
    """

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(description="Nombre del catálogo, el mismo del evento `tool`.")
    arguments: dict[str, StepArgumentOut]
    row_count: int | None = Field(ge=0, description="Filas devueltas; null si falló.")
    failed: bool


class ChatUsageOut(BaseModel):
    """Evento `usage`: el uso de IA de la cuenta en el periodo, tras el turno (ADR-028)."""

    model_config = ConfigDict(extra="forbid")

    percent_used: int = Field(
        ge=0, description="Porcentaje del límite, redondeado hacia abajo; puede pasar de 100."
    )
    near_limit: bool = Field(description="Llega al 80 % del límite (alcanzado o no).")
    limit_reached: bool
    period_end: datetime = Field(description="Cuándo se renueva el límite (excluido).")


class ChatErrorOut(BaseModel):
    """Evento `error`: el turno no ha terminado. La SPA elige el texto por `code`."""

    model_config = ConfigDict(extra="forbid")

    code: ChatErrorCode = Field(
        description="`limit_reached`: límite mensual de IA alcanzado (RF-UC-02); "
        "`unavailable`: el asistente no responde o no puede seguir; `other`: fallo nuestro."
    )
    detail: str
    period_end: datetime | None = Field(
        default=None, description="Con `limit_reached`, cuándo se renueva el límite."
    )


def entity_out(entity: EntityRef) -> ChatEntityOut:
    info = entity.info
    return ChatEntityOut(
        kind=ENTITY_KINDS[entity.kind],
        id=entity.id,
        imported=entity.kind is RefKind.DOCUMENT,
        document_type=None
        if info is None or info.document_type is None
        else info.document_type.value,
        number=None if info is None else info.number,
        issue_date=None if info is None else info.issue_date,
        customer_name=None if info is None else info.customer_name,
        supplier_name=None if info is None else info.supplier_name,
        quote_status=_quote_status(None if info is None else info.quote_status),
    )


def sources_out(finished: TurnFinished) -> ChatSourcesOut:
    return ChatSourcesOut(
        sources=[entity_out(entity) for entity in finished.sources],
        truncated=finished.sources_truncated,
    )


def step_out(step: ToolStepDone) -> ChatStepOut:
    return ChatStepOut(
        tool=step.tool.value,
        arguments={name: _argument(value) for name, value in step.arguments.items()},
        row_count=step.row_count,
        failed=step.failed,
    )


def usage_out(status: UsageStatus) -> ChatUsageOut:
    return ChatUsageOut(
        percent_used=status.percent_used,
        near_limit=status.near_limit,
        limit_reached=status.limit_reached,
        period_end=status.period_end,
    )


def _argument(value: StepValue) -> StepArgumentOut:
    return entity_out(value) if isinstance(value, EntityRef) else value


_QUOTE_STATUSES: Final[Mapping[str, QuoteStatusValue]] = {
    value: value for value in get_args(QuoteStatusValue)
}


def _quote_status(value: str | None) -> QuoteStatusValue | None:
    # Un estado que el contrato no conoce no se inventa: va a null.
    return None if value is None else _QUOTE_STATUSES.get(value)
