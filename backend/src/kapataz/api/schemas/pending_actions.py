"""Esquemas de las propuestas del agente (ADR-018). No exponen el agregado del dominio (ADR-002).

``PendingActionOut`` es a la vez la respuesta de ``/api/pending-actions`` y el
dato del evento ``proposal`` del chat: la tarjeta es la misma al llegar y al
recargar. Lleva lo que enseña la tarjeta, leído del contenido firmado
(``quote``), y lo que creó al ejecutarse (``result``). Nunca la firma ni el
contenido en bruto.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.api.schemas.documents import MoneyText, QuantityText
from kapataz.api.schemas.quotes import PriceSourceOut, QuoteTotalsOut

PendingActionStatusValue = Literal["pending", "confirmed", "executed", "discarded", "expired"]
WriteToolValue = Literal[
    "proponer_presupuesto", "proponer_factura", "proponer_cobro", "proponer_rectificativa"
]


class PendingActionResultOut(BaseModel):
    """Lo que creó la propuesta al confirmarla."""

    kind: Literal["quote", "invoice", "payment"]
    id: UUID
    number: str | None = Field(description="Número del presupuesto creado; null en lo demás.")


class ProposedCustomerOut(BaseModel):
    """``id`` es null si el cliente es nuevo: se crea al confirmar, solo con el nombre (P5)."""

    id: UUID | None
    name: str
    is_new: bool


class ProposedQuoteLineOut(BaseModel):
    position: int = Field(description="Orden de la línea, desde 1.")
    description: str
    quantity: QuantityText
    unit: str | None
    unit_price: MoneyText | None = Field(description="Sin precio: `null` (no suma, RN-06).")
    amount: MoneyText | None
    is_material: bool = Field(description="Cuenta como material para la regla del IVA.")
    price_source: PriceSourceOut = Field(
        description="Sin precio (`none`), `sample_count` dice cuántas muestras hay (RN-07)."
    )


class ProposedQuoteOut(BaseModel):
    """El presupuesto que se crearía, tal como está firmado. Los importes son del dominio."""

    title: str
    summary: str
    customer: ProposedCustomerOut
    subject: str | None
    lines: list[ProposedQuoteLineOut]
    totals: QuoteTotalsOut


class PendingActionOut(BaseModel):
    """Una propuesta del agente, con lo que enseña su tarjeta."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    conversation_id: UUID
    tool: WriteToolValue
    status: PendingActionStatusValue = Field(
        description="Tras confirmar, `executed`; tras descartar, `discarded`. Un segundo "
        "Confirmar o Descartar devuelve lo mismo que el primero."
    )
    created_at: datetime
    expires_at: datetime
    resolved_at: datetime | None = Field(description="Cuándo se confirmó, descartó o caducó.")
    executed_at: datetime | None
    quote: ProposedQuoteOut | None = Field(
        description="De `proponer_presupuesto`. Null en las demás, o si no se puede leer: "
        "entonces la tarjeta no se puede confirmar."
    )
    result: PendingActionResultOut | None = Field(
        description="Lo que creó al ejecutarse (el presupuesto, la factura o el cobro)."
    )
