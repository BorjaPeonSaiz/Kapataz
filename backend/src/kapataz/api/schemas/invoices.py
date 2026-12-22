"""Esquemas de facturas (Bloque 8, ``docs/08`` §2, §8 y §9).

No exponen los agregados del dominio (ADR-002). Los importes van como texto
decimal con dos cifras (RN-01) y los calcula el dominio; la API solo los
traslada.
"""

from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kapataz.api.schemas.documents import MoneyText, PercentText, QuantityText
from kapataz.api.schemas.professional import SeriesClashOut
from kapataz.api.schemas.quotes import (
    VISIBLE_TEXT,
    QuoteStatusValue,
    RatePercentText,
    RecipientTypeValue,
    VatPendingReasonValue,
    VatRateReasonValue,
    VatStatusValue,
)
from kapataz.domain.aeat_limits import (
    MAX_DESCRIPTION_LENGTH,
    MAX_PARTY_NAME_LENGTH,
    MAX_SERIES_NUMBER_LENGTH,
)
from kapataz.domain.billing.invoice import MAX_INVOICE_LINES
from kapataz.domain.billing.line_item import MAX_LINE_DESCRIPTION_LENGTH
from kapataz.domain.catalog.model import MAX_UNIT_LENGTH
from kapataz.domain.customers.model import MAX_ADDRESS_LENGTH

InvoiceStatusValue = Literal["draft", "issued"]
InvoiceKindValue = Literal["invoice", "corrective"]
InvoicePhaseValue = Literal["full", "advance", "progress", "final"]
LineOriginValue = Literal["quote", "additional", "prior_invoice"]
InvoiceWarningValue = Literal[
    "material_over_limit",
    "material_near_limit",
    "extra_vat_due",
    "bank_payment_required",
    "exceeds_pending",
]
FinalOutcomeValue = Literal["invoice", "settled", "overbilled"]
MissingIssueFieldValue = Literal[
    "description",
    "lines",
    "recipient_type",
    "dwelling_over_two_years",
    "due_date",
    "guarantee_due_date",
    "issuer_name",
    "issuer_tax_id",
    "issuer_address",
    "recipient_tax_id",
    "recipient_address",
]
PhaseUnavailableValue = Literal[
    "quote_not_accepted",
    "quote_invoiced",
    "already_prepared",
    "already_issued",
    "no_works",
    "no_prior_phases",
    "phase_not_issued",
    "prior_invoices_changed",
    "overbilled",
    "nothing_to_invoice",
    "still_to_invoice",
]


CorrectionTypeValue = Literal["substitution", "difference"]
CorrectiveClassValue = Literal["R1", "R2", "R3", "R4"]
CorrectionCauseValue = Literal["wrong_data", "wrong_amount", "work_changed", "wrong_vat", "not_due"]
CorrectionObstacleValue = Literal[
    "draft_exists",
    "difference_corrective",
    "guarantee",
    "shared_correction",
    "vat_increase",
    "nothing_to_correct",
    "exceeds_invoiced",
    "not_overbilled",
]
PaymentStatusValue = Literal["pending", "partially_paid", "paid", "nothing_due", "refund_due"]
PaymentMethodValue = Literal["cash", "card", "transfer", "bizum", "cheque", "deposit"]
MovementKindValue = Literal["payment", "refund"]
InvoiceFilterValue = Literal["all", "draft", "unpaid", "overdue", "paid", "refund_due"]
AuditActorValue = Literal["user", "agent_confirmed", "system"]
InvoiceEventValue = Literal[
    "invoice_draft_created",
    "invoice_draft_deleted",
    "invoice_issued",
    "corrective_issued",
    "payment_registered",
    "refund_registered",
    "payment_voided",
]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ salida


class InvoiceCustomerOut(BaseModel):
    id: UUID
    name: str = Field(description="En una emitida, el nombre con el que se emitió.")


class InvoiceQuoteOut(BaseModel):
    id: UUID
    number: str


class InvoicePartyOut(BaseModel):
    """Emisor o destinatario, completo (RN-F-06)."""

    name: str
    tax_id: str
    address: str


class InvoiceLineOut(BaseModel):
    position: int = Field(description="Orden de la línea, desde 1.")
    description: str
    quantity: QuantityText
    unit: str | None
    unit_price: MoneyText
    discount_pct: PercentText | None
    is_material: bool
    outside_works: bool
    amount: MoneyText = Field(description="Base de la línea con su descuento.")
    origin: LineOriginValue | None = Field(
        description="`null` si la factura no sale de un presupuesto (RF-FA-12)."
    )
    quote_line_id: UUID | None
    prior_invoice_id: UUID | None = Field(
        description="En la fase final, la factura que resta. La pone el servidor (RN-F-12)."
    )


class InvoiceTaxRowOut(BaseModel):
    rate: RatePercentText | None = Field(description="`null` con inversión del sujeto pasivo.")
    base: MoneyText
    amount: MoneyText


class InvoiceTotalsOut(BaseModel):
    """Importes del dominio. Con el IVA pendiente no hay cuota ni total."""

    base: MoneyText
    vat_status: VatStatusValue
    vat_pending_reason: VatPendingReasonValue | None
    works_rate: RatePercentText | None = Field(description="Tipo de la obra (RN-F-13).")
    rate_reasons: list[VatRateReasonValue] = Field(description="Por qué la obra no va al 10 %.")
    breakdown: list[InvoiceTaxRowOut]
    tax: MoneyText | None
    total: MoneyText | None
    withholding: MoneyText = Field(description="Retención de IRPF.")
    guarantee: MoneyText = Field(description="Garantía: lo que se cobra más adelante.")
    amount_due: MoneyText | None = Field(description="Lo que se cobra ahora.")


class InvoiceGuaranteeOut(BaseModel):
    rate_pct: PercentText
    due_date: date


class PendingExcessOut(BaseModel):
    """La factura supera lo que queda por facturar del presupuesto (RN-F-11)."""

    pending: MoneyText = Field(description="Lo que quedaba, sin contar esta factura.")
    excess: MoneyText = Field(description="Lo que lo supera: se manda al emitir para aceptarlo.")


class RemovedWorkOut(BaseModel):
    """Trabajo presupuestado que no se ha hecho, o no entero."""

    quote_line_id: UUID
    description: str
    quoted_base: MoneyText
    realized_base: MoneyText


class CorrectedInvoiceOut(BaseModel):
    invoice_id: UUID
    number: str
    base: MoneyText = Field(description="Lo que se le quita, en negativo.")


class CorrectionProposalOut(BaseModel):
    """La rectificativa que corresponde si se ha facturado de más (RN-F-12)."""

    rate: RatePercentText | None = Field(description="`null` con inversión del sujeto pasivo.")
    base: MoneyText
    tax: MoneyText
    invoices: list[CorrectedInvoiceOut]


class FinalPhaseOut(BaseModel):
    """Qué sale de un borrador de fase final (``docs/08`` §8.3)."""

    outcome: FinalOutcomeValue = Field(
        description="`invoice`: queda algo por facturar. `settled`: lo hecho es justo lo "
        "facturado, se da la obra por facturada. `overbilled`: se ha facturado de más."
    )
    service_base: MoneyText = Field(description="Servicio prestado.")
    prior_base: MoneyText = Field(description="Lo facturado en las fases anteriores.")
    extra_vat: MoneyText = Field(
        description="IVA que ingresa el profesional si la obra pasó del 10 % al 21 % (RN-F-13)."
    )
    corrections: list[CorrectionProposalOut] = Field(description="Solo con `overbilled`.")
    removed_works: list[RemovedWorkOut] = Field(description="Solo con `overbilled`.")


class InvoiceReferenceOut(BaseModel):
    id: UUID
    number: str


class RectifiedInvoiceOut(BaseModel):
    invoice_id: UUID
    number: str
    issue_date: date
    base: MoneyText | None = Field(description="Base rectificada; solo por sustitución.")
    tax: MoneyText | None = Field(description="Cuota rectificada; solo por sustitución.")


class CorrectionOut(BaseModel):
    """Lo que hace de una factura una rectificativa (RN-F-03)."""

    type: CorrectionTypeValue
    invoice_class: CorrectiveClassValue = Field(description="Clase de la AEAT.")
    reason: str
    rectified: list[RectifiedInvoiceOut]


class BalanceOut(BaseModel):
    """Saldo que comparten una factura y sus rectificativas (ADR-037)."""

    status: PaymentStatusValue
    collectible: MoneyText = Field(description="Lo que se cobra en total.")
    paid: MoneyText = Field(description="Cobros menos devoluciones, sin los anulados.")
    pending: MoneyText = Field(description="Lo que queda por cobrar; `0.00` si no queda nada.")
    refundable: MoneyText = Field(description="Lo que hay que devolver; `0.00` si nada.")
    due_now: MoneyText = Field(
        description="De lo pendiente, lo que se cobra ya: sin la garantía que no ha vencido."
    )
    overdue: MoneyText = Field(description="Lo vencido hoy: nunca más que lo pendiente.")
    days_overdue: int | None
    next_due: date | None = Field(
        description="Vencimiento de lo más antiguo sin cobrar, haya pasado o no."
    )


class MovementOut(BaseModel):
    """Un cobro o una devolución. Uno anulado sigue a la vista, pero no cuenta."""

    id: UUID
    kind: MovementKindValue
    amount: MoneyText
    paid_at: date
    method: PaymentMethodValue
    invoice: InvoiceReferenceOut = Field(description="La factura en la que se apuntó.")
    voided_at: datetime | None


class RelatedInvoiceOut(BaseModel):
    """Otra factura que comparte el saldo."""

    id: UUID
    number: str
    kind: InvoiceKindValue
    correction_type: CorrectionTypeValue | None
    issue_date: date
    total: MoneyText


class SettlementOut(BaseModel):
    """Cómo está el cobro de una factura emitida."""

    balance: BalanceOut
    movements: list[MovementOut] = Field(description="De todo el grupo, por fecha.")
    shared_with: list[RelatedInvoiceOut] = Field(
        description="Las demás facturas del mismo saldo, de la más antigua a la última."
    )
    substituted_by: InvoiceReferenceOut | None = Field(
        description="Si la hay, se cobra y se corrige esa (`/problemas/factura-ya-sustituida`)."
    )
    warn_methods: list[PaymentMethodValue] = Field(
        description="Formas de pago que pueden hacer perder el 10 % de IVA (RN-F-13). Se avisa; "
        "no se impide."
    )


class InvoiceOut(BaseModel):
    """Una factura o un borrador, con lo que le falta para emitirse."""

    id: UUID
    kind: InvoiceKindValue
    status: InvoiceStatusValue
    phase: InvoicePhaseValue | None = Field(description="`null` en una rectificativa.")
    number: str | None = Field(description="`null` en un borrador: se asigna al emitir.")
    issue_date: date | None
    issued_at: datetime | None
    customer: InvoiceCustomerOut
    quote: InvoiceQuoteOut | None
    description: str | None
    gross_amount: MoneyText | None = Field(
        description="En un anticipo, lo cobrado con IVA incluido (RN-F-12)."
    )
    lines: list[InvoiceLineOut]
    recipient_type: RecipientTypeValue | None = Field(
        description="Para quién es la obra. Si sale de un presupuesto, el suyo."
    )
    dwelling_over_two_years: bool | None
    reverse_charge: bool
    withholding_pct: PercentText | None
    last_withholding_pct: PercentText | None = Field(
        description=(
            "Solo en un borrador: la retención de la última factura emitida a una empresa, si la "
            "llevaba. Se ofrece, no se aplica."
        )
    )
    guarantee: InvoiceGuaranteeOut | None
    operation_date: date | None
    due_date: date | None = Field(
        description="En un borrador, solo si se ha puesto a mano: si no, sale al emitir."
    )
    issuer: InvoicePartyOut | None = Field(description="Solo en una emitida.")
    recipient: InvoicePartyOut | None = Field(description="Solo en una emitida.")
    totals: InvoiceTotalsOut
    warnings: list[InvoiceWarningValue]
    pending_excess: PendingExcessOut | None = Field(
        description="Solo en un borrador de un presupuesto que supera lo pendiente."
    )
    final: FinalPhaseOut | None = Field(description="Solo en un borrador de fase final.")
    correction: CorrectionOut | None = Field(description="Solo en una rectificativa.")
    settlement: SettlementOut | None = Field(description="Solo en una emitida.")
    missing: list[MissingIssueFieldValue] = Field(
        description="Lo que falta para emitir hoy; vacío si se puede o si ya está emitida."
    )
    created_at: datetime
    lock_version: int = Field(
        description="Se devuelve tal cual al cambiarla; si otro la guardó antes, 409."
    )


class InvoiceDraftsOut(BaseModel):
    """Los borradores que salen de un presupuesto: dos si algo solo se vende (D8)."""

    items: list[InvoiceOut] = Field(description="Primero el de la obra.")


class QuoteBillingInvoiceOut(BaseModel):
    """Una factura, una rectificativa o un borrador de la obra."""

    id: UUID
    kind: InvoiceKindValue
    status: InvoiceStatusValue
    phase: InvoicePhaseValue | None
    number: str | None
    issue_date: date | None
    base: MoneyText
    total: MoneyText


class QuotePhaseOut(BaseModel):
    phase: InvoicePhaseValue
    available: bool
    reason: PhaseUnavailableValue | None = Field(description="Por qué no se puede preparar.")
    separate_outside: bool = Field(
        description="Se prepararían dos facturas: lo que solo se vende va en la suya, al 21 %."
    )


class QuoteLineBillingOut(BaseModel):
    """Una línea de la obra, para la certificación."""

    quote_line_id: UUID
    description: str
    unit: str | None
    unit_price: MoneyText | None
    quantity: QuantityText
    certified: str = Field(description="Lo ya certificado, con los borradores.")
    remaining: str = Field(description="Lo que queda; `0` si se ha certificado todo o más.")


class QuoteBillingOut(BaseModel):
    """Lo facturado de un presupuesto frente a lo presupuestado (RF-FA-11, RN-F-11)."""

    quote_id: UUID
    number: str
    status: QuoteStatusValue
    quoted: MoneyText = Field(description="Base presupuestada.")
    invoiced: MoneyText = Field(description="Base facturada, con borradores y rectificativas.")
    pending: MoneyText
    difference: MoneyText = Field(description="Facturado menos presupuestado.")
    works_rate: RatePercentText | None = Field(description="Tipo de la obra (RN-F-13).")
    extra_vat: MoneyText = Field(
        description="IVA que ingresa el profesional si la final va al 21 % y hubo fases al 10 %."
    )
    invoices: list[QuoteBillingInvoiceOut]
    phases: list[QuotePhaseOut]
    lines: list[QuoteLineBillingOut]


class IssueSummaryOut(BaseModel):
    """Lo que se confirma antes de emitir (``docs/08`` §9). No cambia nada."""

    lock_version: int
    number: str = Field(description="El número que tendría si se emitiera ahora.")
    issue_date: date
    due_date: date | None
    customer_name: str
    description: str | None
    issuer: InvoicePartyOut | None = Field(description="`null` si le falta algún dato.")
    recipient: InvoicePartyOut | None = Field(description="`null` si le falta algún dato.")
    totals: InvoiceTotalsOut
    warnings: list[InvoiceWarningValue]
    pending_excess: PendingExcessOut | None = Field(
        description="Hay que aceptarlo: sin `accepted_excess` no se emite (RN-F-11)."
    )
    extra_vat: MoneyText = Field(description="Como en el borrador de la fase final.")
    missing: list[MissingIssueFieldValue]
    series_clash: SeriesClashOut | None = Field(
        description="La serie parece la de las facturas importadas de este año: no se puede emitir."
    )
    demo: bool = Field(description="Llevará la marca «Documento de demostración».")
    balance_after: BalanceOut | None = Field(
        description="En una rectificativa, el saldo que quedará al emitirla: si hay que devolver."
    )


class InvoiceSummaryOut(BaseModel):
    """Una factura en el listado (``docs/08`` §7)."""

    id: UUID
    kind: InvoiceKindValue
    status: InvoiceStatusValue
    phase: InvoicePhaseValue | None
    number: str | None
    customer: InvoiceCustomerOut
    description: str | None
    issue_date: date | None
    due_date: date | None
    total: MoneyText | None = Field(
        description="`null` en un borrador al que le faltan datos para decidir el IVA."
    )
    balance: BalanceOut | None = Field(
        description="Solo en la factura más antigua sin sustituir de las que lo comparten: así "
        "no se cuenta dos veces."
    )
    balance_with: InvoiceReferenceOut | None = Field(description="La que lleva su saldo.")
    substituted_by: InvoiceReferenceOut | None
    rectified: bool = Field(
        description="La corrige una rectificativa emitida por diferencias: chip «Rectificada»."
    )


class InvoiceCountsOut(BaseModel):
    """Cuántas facturas hay en cada filtro, con la misma búsqueda."""

    all: int
    draft: int
    unpaid: int
    overdue: int
    paid: int
    refund_due: int


class InvoicePageOut(BaseModel):
    items: list[InvoiceSummaryOut]
    next_cursor: str | None = Field(description="`null` en la última página.")
    counts: InvoiceCountsOut


class OverdueOut(BaseModel):
    """Aviso de vencidas (RF-FA-14)."""

    count: int
    amount: MoneyText = Field(description="Lo vencido, no el total de las facturas.")


class ClaimOut(BaseModel):
    """Mensaje para reclamar lo vencido; lo edita y lo envía el usuario."""

    text: str
    overdue: MoneyText
    due_date: date
    has_iban: bool = Field(description="Sin IBAN en «Mis datos», el texto no dice dónde pagar.")


class InvoiceEventOut(BaseModel):
    """Un evento del historial (RF-FA-08). Sin importes ni nombres: solo qué, quién y cuándo."""

    occurred_at: datetime
    actor: AuditActorValue = Field(
        description="`agent_confirmed`: una propuesta del asistente que el usuario confirmó."
    )
    event_type: InvoiceEventValue
    invoice: InvoiceReferenceOut | None = Field(
        description="La factura del grupo de la que es el evento, si no es la pedida."
    )
    phase: InvoicePhaseValue | None = Field(description="Solo al emitir una factura.")
    correction_type: CorrectionTypeValue | None = Field(
        description="Solo al emitir una rectificativa."
    )
    method: PaymentMethodValue | None = Field(description="Solo en un cobro o una devolución.")


class InvoiceHistoryOut(BaseModel):
    """Del más reciente al más antiguo, con los de las facturas que comparten su saldo."""

    items: list[InvoiceEventOut]


class CorrectionCauseOut(BaseModel):
    cause: CorrectionCauseValue
    available: bool
    reason: CorrectionObstacleValue | None = Field(description="Por qué no se puede usar.")
    correction_type: CorrectionTypeValue
    invoice_class: CorrectiveClassValue = Field(
        description="Provisional, pendiente del asesor fiscal."
    )


class CorrectableLineOut(BaseModel):
    position: int
    description: str
    quantity: QuantityText
    unit: str | None
    unit_price: MoneyText
    discount_pct: PercentText | None
    is_material: bool
    outside_works: bool
    invoiced: MoneyText = Field(
        description="Base facturada hoy, con lo que ya ajustaron otras rectificativas."
    )


class CorrectionOptionsOut(BaseModel):
    """Qué se puede corregir de una factura emitida (``docs/08`` §10.2)."""

    draft_id: UUID | None = Field(
        description="El borrador de rectificativa que ya hay: se abre ese, no se crea otro."
    )
    causes: list[CorrectionCauseOut]
    lines: list[CorrectableLineOut] = Field(description="Vacía en un anticipo.")
    gross_amount: MoneyText | None = Field(
        description="En un anticipo, lo facturado hoy con IVA incluido."
    )


# ------------------------------------------------------------------ entrada


class InvoiceCreateIn(_Input):
    customer_id: UUID
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)


class _QuotePhaseIn(_Input):
    reverse_charge: bool = Field(
        default=False, description="Inversión del sujeto pasivo: solo con una empresa (RF-FA-05)."
    )


class QuoteFullIn(_QuotePhaseIn):
    """Todo el presupuesto de una vez."""

    phase: Literal["full"]


class QuoteAdvanceIn(_QuotePhaseIn):
    """El cliente ha pagado algo antes de empezar."""

    phase: Literal["advance"]
    gross_amount: MoneyText = Field(description="Lo cobrado, con IVA incluido (RN-F-12).")


class DoneLineIn(_Input):
    quote_line_id: UUID
    quantity: QuantityText = Field(description="Lo hecho ahora, mayor que cero.")


class QuoteProgressIn(_QuotePhaseIn):
    """Certificación: lo hecho ahora de cada línea. Los adicionales se añaden en el borrador."""

    phase: Literal["progress"]
    lines: list[DoneLineIn] = Field(max_length=MAX_INVOICE_LINES)

    @model_validator(mode="after")
    def _each_line_once(self) -> Self:
        ids = [line.quote_line_id for line in self.lines]
        if len(set(ids)) != len(ids):
            msg = "Una línea del presupuesto solo va una vez."
            raise ValueError(msg)
        return self


class QuoteFinalIn(_QuotePhaseIn):
    """La obra está terminada: parte de todo lo presupuestado y resta lo facturado."""

    phase: Literal["final"]


QuoteInvoiceIn = Annotated[
    QuoteFullIn | QuoteAdvanceIn | QuoteProgressIn | QuoteFinalIn, Field(discriminator="phase")
]


class QuoteCloseBillingIn(_Input):
    """El borrador de la fase final que se queda en 0,00 €."""

    final_draft_id: UUID
    lock_version: int = Field(ge=0, description="El `lock_version` del borrador que se leyó.")


class InvoiceLineIn(_Input):
    description: str = Field(
        min_length=1, max_length=MAX_LINE_DESCRIPTION_LENGTH, pattern=VISIBLE_TEXT
    )
    quantity: QuantityText
    unit: str | None = Field(default=None, max_length=MAX_UNIT_LENGTH)
    unit_price: MoneyText
    discount_pct: PercentText | None = None
    is_material: bool = False
    outside_works: bool = False
    quote_line_id: UUID | None = Field(
        default=None,
        description="La línea del presupuesto de la que sale. Sin ella, en una factura de un "
        "presupuesto, es trabajo adicional.",
    )


class InvoiceGuaranteeIn(_Input):
    rate_pct: PercentText
    due_date: date


class InvoiceDraftIn(_Input):
    """Todo el contenido a la vez: un campo que falta no borra nada por descuido."""

    lock_version: int = Field(ge=0, description="El `lock_version` que se leyó.")
    customer_id: UUID
    description: str | None = Field(max_length=MAX_DESCRIPTION_LENGTH)
    gross_amount: MoneyText | None = Field(
        default=None, description="Obligatorio en un anticipo, y solo en él: lo cobrado."
    )
    lines: list[InvoiceLineIn] = Field(
        max_length=MAX_INVOICE_LINES,
        description="En un anticipo, una, de la que solo cuenta el texto. En la fase final, sin "
        "las que restan facturas anteriores.",
    )
    recipient_type: RecipientTypeValue | None
    dwelling_over_two_years: bool | None
    reverse_charge: bool
    withholding_pct: PercentText | None
    guarantee: InvoiceGuaranteeIn | None
    operation_date: date | None
    due_date: date | None


# Un NIF como lo imprime el resumen, con holgura.
_MAX_SHOWN_TAX_ID = 20


class InvoicePartyIn(_Input):
    """El emisor o el destinatario como se vio en la hoja."""

    name: str = Field(max_length=MAX_PARTY_NAME_LENGTH)
    tax_id: str = Field(max_length=_MAX_SHOWN_TAX_ID)
    address: str = Field(max_length=MAX_ADDRESS_LENGTH)


class InvoiceIssueIn(_Input):
    """Lo que el usuario vio en la hoja: si algo ha cambiado, no se emite."""

    lock_version: int = Field(ge=0)
    number: str = Field(min_length=1, max_length=MAX_SERIES_NUMBER_LENGTH)
    issue_date: date
    due_date: date | None = Field(description="El `due_date` del resumen.")
    issuer: InvoicePartyIn | None = Field(description="El `issuer` del resumen.")
    recipient: InvoicePartyIn | None = Field(description="El `recipient` del resumen.")
    accepted_excess: MoneyText | None = Field(
        default=None, description="El `excess` que se ha aceptado, si lo había (RN-F-11)."
    )


class MovementIn(_Input):
    """Un cobro o una devolución."""

    kind: MovementKindValue
    amount: MoneyText = Field(description="Siempre en positivo.")
    paid_at: date = Field(description="No puede ser posterior a hoy.")
    method: PaymentMethodValue


class _CorrectionIn(_Input):
    reason: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_DESCRIPTION_LENGTH,
        pattern=VISIBLE_TEXT,
        description="Sin él, el que corresponde a lo que ha pasado.",
    )


def _check_positions(positions: list[int]) -> None:
    if len(set(positions)) != len(positions):
        msg = "Una línea solo va una vez."
        raise ValueError(msg)


class CorrectTextIn(_Input):
    position: int = Field(ge=1)
    description: str = Field(
        min_length=1, max_length=MAX_LINE_DESCRIPTION_LENGTH, pattern=VISIBLE_TEXT
    )


class CorrectDataIn(_CorrectionIn):
    """Un dato mal. El cliente, el NIF y el domicilio se corrigen en la ficha del cliente."""

    cause: Literal["wrong_data"]
    description: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_DESCRIPTION_LENGTH,
        pattern=VISIBLE_TEXT,
        description="La descripción correcta; sin ella, la que tenía.",
    )
    lines: list[CorrectTextIn] = Field(default_factory=list, max_length=MAX_INVOICE_LINES)

    @model_validator(mode="after")
    def _each_line_once(self) -> Self:
        _check_positions([line.position for line in self.lines])
        return self


class CorrectLineIn(_Input):
    """Cómo tenía que ser una línea: nadie escribe la diferencia."""

    position: int = Field(ge=1)
    quantity: QuantityText | None = Field(description="`null` si ese trabajo no se ha hecho.")
    unit_price: MoneyText
    discount_pct: PercentText | None = None


class CorrectAmountIn(_CorrectionIn):
    """Una cantidad o un precio equivocado, o un descuento, devolución o trabajo quitado."""

    cause: Literal["wrong_amount", "work_changed"]
    lines: list[CorrectLineIn] = Field(
        default_factory=list, max_length=MAX_INVOICE_LINES, description="Solo las que cambian."
    )
    gross_amount: MoneyText | None = Field(
        default=None, description="En un anticipo, en vez de las líneas: lo cobrado de verdad."
    )


class CorrectLineVatIn(_Input):
    position: int = Field(ge=1)
    is_material: bool
    outside_works: bool


class CorrectVatIn(_CorrectionIn):
    """Los datos que deciden el IVA de la obra (RN-F-13)."""

    cause: Literal["wrong_vat"]
    recipient_type: RecipientTypeValue
    dwelling_over_two_years: bool | None
    reverse_charge: bool = False
    lines: list[CorrectLineVatIn] = Field(default_factory=list, max_length=MAX_INVOICE_LINES)

    @model_validator(mode="after")
    def _each_line_once(self) -> Self:
        _check_positions([line.position for line in self.lines])
        return self


class CorrectNotDueIn(_CorrectionIn):
    """La factura no tenía que existir, o era para otro cliente."""

    cause: Literal["not_due"]


CorrectionIn = Annotated[
    CorrectDataIn | CorrectAmountIn | CorrectVatIn | CorrectNotDueIn, Field(discriminator="cause")
]


class OverbillingCorrectionIn(_Input):
    lock_version: int = Field(ge=0, description="El del borrador de la fase final.")


class CorrectiveDraftIn(_Input):
    """Lo único que se edita; para cambiar las cantidades se borra y se empieza de nuevo."""

    lock_version: int = Field(ge=0, description="El `lock_version` que se leyó.")
    reason: str = Field(min_length=1, max_length=MAX_DESCRIPTION_LENGTH, pattern=VISIBLE_TEXT)
    description: str | None = Field(max_length=MAX_DESCRIPTION_LENGTH)


class InvoiceBookOut(BaseModel):
    """Lo que entra en la exportación de un periodo, antes de descargarla."""

    start: date
    end: date
    count: int
    base: MoneyText
    tax: MoneyText
    total: MoneyText = Field(
        description=(
            "Base más cuota. Como en lo facturado, una rectificativa por sustitución suma solo "
            "la diferencia."
        )
    )
    demo: bool
