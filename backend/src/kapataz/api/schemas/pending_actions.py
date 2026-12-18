"""Esquemas de las propuestas del agente (ADR-018). No exponen el agregado del dominio (ADR-002).

``PendingActionOut`` es a la vez la respuesta de ``/api/pending-actions`` y el
dato del evento ``proposal`` del chat: la tarjeta es la misma al llegar y al
recargar. Lleva lo que enseña la tarjeta, leído del contenido firmado
(``quote``), y lo que creó al ejecutarse (``result``). Nunca la firma ni el
contenido en bruto.
"""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.api.schemas.documents import MoneyText, QuantityText
from kapataz.api.schemas.invoices import (
    CorrectionCauseValue,
    CorrectionTypeValue,
    InvoicePhaseValue,
    PaymentMethodValue,
    PaymentStatusValue,
)
from kapataz.api.schemas.quotes import PriceSourceKindValue, PriceSourceOut, QuoteTotalsOut

PendingActionStatusValue = Literal["pending", "confirmed", "executed", "discarded", "expired"]
WriteToolValue = Literal[
    "proponer_presupuesto", "proponer_factura", "proponer_cobro", "proponer_rectificativa"
]


class PendingActionResultOut(BaseModel):
    """Lo que creó la propuesta al confirmarla."""

    kind: Literal["quote", "invoice", "payment"]
    id: UUID
    number: str | None = Field(
        description="Número del presupuesto o de la factura, si ya lo tiene; null en un borrador "
        "de factura y en un cobro."
    )
    exists: bool = Field(
        description="False si lo creado ya no existe: un borrador se puede borrar después "
        "(CA-FA-53). Entonces la tarjeta lo dice y no enlaza."
    )
    invoice_id: UUID | None = Field(
        description="La factura a la que lleva la tarjeta: la creada o la del cobro. Null en un "
        "presupuesto y en una factura que ya no existe."
    )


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


class ProposedInvoiceLineOut(BaseModel):
    description: str
    quantity: QuantityText
    unit: str | None
    unit_price: MoneyText = Field(description="Sin IVA.")
    discount: str | None = Field(description="Porcentaje de descuento, si lo lleva.")
    amount: MoneyText = Field(description="Base de la línea.")
    price_source: PriceSourceKindValue | None = Field(
        description="De dónde sale el precio en una factura suelta (ADR-023); null si sale de "
        "un presupuesto."
    )


class ProposedInvoiceDraftOut(BaseModel):
    """Un borrador que saldría, con sus importes calculados por el dominio."""

    phase: InvoicePhaseValue | None = Field(description="Null en una factura suelta.")
    description: str | None = Field(
        description="De qué es: el asunto del PDF y la descripción del registro de alta. Sale "
        "en la tarjeta porque acaba en la factura (S7-02)."
    )
    lines: list[ProposedInvoiceLineOut]
    base: MoneyText
    tax: MoneyText
    total: MoneyText


class ProposalWarningOut(BaseModel):
    """RN-F-11: supera lo que queda por facturar; se confirma otra vez al emitir."""

    code: Literal["exceeds_pending"]
    pending: MoneyText
    excess: MoneyText


class ProposedReferenceOut(BaseModel):
    id: UUID
    number: str | None


class ProposedInvoiceOut(BaseModel):
    """La factura que se prepararía, tal como está firmada. Al confirmar, solo el borrador."""

    title: str
    summary: str
    customer: ProposedCustomerOut
    quote: ProposedReferenceOut | None = Field(description="El presupuesto que se factura.")
    phase: InvoicePhaseValue | None
    drafts: list[ProposedInvoiceDraftOut] = Field(
        description="Uno, o dos si lo que se vende aparte va a otro tipo de IVA (D8)."
    )
    warnings: list[ProposalWarningOut]


class ProposedLineChangeOut(BaseModel):
    """Cómo era una línea y cómo tenía que ser. ``quantity_after`` null: no se hizo."""

    description: str
    quantity_before: QuantityText
    unit_price_before: MoneyText
    quantity_after: QuantityText | None
    unit_price_after: MoneyText


class ProposedBalanceOut(BaseModel):
    """El saldo que quedaría al emitir la rectificativa (ADR-037)."""

    status: PaymentStatusValue
    pending: MoneyText
    refundable: MoneyText


class ProposedAdvanceOut(BaseModel):
    """En la rectificativa de un anticipo: lo facturado hoy y lo cobrado de verdad, con IVA."""

    invoiced: MoneyText
    collected: MoneyText


class ProposedCorrectionOut(BaseModel):
    """La rectificativa que se prepararía. Al confirmar, solo el borrador."""

    title: str
    summary: str
    invoice: ProposedReferenceOut
    customer_name: str | None
    cause: CorrectionCauseValue
    reason: str | None
    correction_type: CorrectionTypeValue
    changes: list[ProposedLineChangeOut] = Field(
        description="Las líneas que cambian; vacía si se anula entera, cambian los datos o es "
        "un anticipo."
    )
    advance: ProposedAdvanceOut | None = Field(
        description="Solo en la de un anticipo por cantidad o trabajo cambiado."
    )
    draft: ProposedInvoiceDraftOut
    balance_after: ProposedBalanceOut


class ProposedPaymentOut(BaseModel):
    """El cobro que se apuntaría. Al confirmar, queda apuntado."""

    title: str
    summary: str
    invoice: ProposedReferenceOut
    customer_name: str | None
    amount: MoneyText
    paid_at: date
    method: PaymentMethodValue
    pending_after: MoneyText = Field(description="Lo que quedará por cobrar; negativo, a devolver.")
    method_warning: bool = Field(
        description="Efectivo o Bizum en una obra al 10 %: se avisa, no se impide (RN-F-13)."
    )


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
    invoice: ProposedInvoiceOut | None = Field(description="De `proponer_factura`; igual.")
    correction: ProposedCorrectionOut | None = Field(
        description="De `proponer_rectificativa`; igual."
    )
    payment: ProposedPaymentOut | None = Field(description="De `proponer_cobro`; igual.")
    result: PendingActionResultOut | None = Field(
        description="Lo que creó al ejecutarse (el presupuesto, la factura o el cobro)."
    )
