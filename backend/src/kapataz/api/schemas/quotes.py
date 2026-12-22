"""Esquemas de presupuestos, catálogo, clientes y precio habitual (Bloque 7, ``docs/07`` §2).

No exponen los agregados del dominio (ADR-002). Los importes van como texto
decimal con dos cifras (RN-01): nunca un número de coma flotante. Los totales
los calcula el dominio (``quote_totals``); la API solo los traslada.
"""

from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kapataz.api.errors import Problem
from kapataz.api.schemas.documents import MoneyText, PercentText, QuantityText
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.billing.line_item import MAX_LINE_DESCRIPTION_LENGTH
from kapataz.domain.billing.quote import (
    DEFAULT_VALIDITY_DAYS,
    MAX_CONDITIONS_LENGTH,
    MAX_QUOTE_LINES,
    MAX_VALIDITY_DAYS,
)
from kapataz.domain.catalog.model import MAX_CONCEPT_LENGTH, MAX_UNIT_LENGTH
from kapataz.domain.customers.model import MAX_ADDRESS_LENGTH
from kapataz.domain.documents.extraction import MAX_SUBJECT_LENGTH

QuoteStatusValue = Literal[
    "draft", "sent", "accepted", "rejected", "expired", "partially_invoiced", "invoiced"
]
VersionStateValue = Literal["draft", "sent", "superseded"]
RecipientTypeValue = Literal["private", "community", "business", "rented_dwelling"]
PriceSourceKindValue = Literal["catalog", "history_median", "similar_quote", "manual", "none"]
PriceReferenceKindValue = Literal["catalog_item", "quote", "historical_quote"]
MissingFieldValue = Literal[
    "lines", "line_price", "recipient_type", "dwelling_over_two_years", "issuer"
]
VatStatusValue = Literal["resolved", "pending"]
VatPendingReasonValue = Literal["recipient", "dwelling"]
VatRateReasonValue = Literal["recipient_not_eligible", "dwelling_too_recent", "material_over_limit"]
RatePercentText = Annotated[str, Field(pattern=r"^(4|10|21)$")]
# Al menos un carácter que se ve. ``\s`` no cubre todo lo que recorta ``str.strip``
# (U+001C a U+001F), y un concepto que queda vacío al recortarlo no vale.
VISIBLE_TEXT = r"[^\s\x00-\x1f]"


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ salida


class PriceSourceOut(BaseModel):
    """De dónde sale un precio (RN-06). La mediana lleva sus muestras y su rango (RN-07)."""

    kind: PriceSourceKindValue
    sample_count: int | None
    min: MoneyText | None
    max: MoneyText | None
    excluded_count: int | None
    reference_id: UUID | None
    reference_kind: PriceReferenceKindValue | None
    reference_number: str | None = Field(
        description="Número del presupuesto citado (`P-2026-0012`), si es de la app."
    )


class ReplacedProposalOut(BaseModel):
    """El precio que proponía la app antes de cambiarlo a mano: «Cambiado por ti. Antes: …»."""

    unit_price: MoneyText
    price_source: PriceSourceOut


class QuoteLineOut(BaseModel):
    id: UUID
    position: int = Field(description="Orden de la línea, desde 1.")
    description: str
    quantity: QuantityText
    unit: str | None
    unit_price: MoneyText | None = Field(description="Sin precio: `null` (no suma, RN-06).")
    discount_pct: PercentText | None
    is_material: bool
    outside_works: bool
    amount: MoneyText | None = Field(description="Base de la línea con su descuento.")
    price_source: PriceSourceOut
    replaced_proposal: ReplacedProposalOut | None


class TaxRowOut(BaseModel):
    rate: RatePercentText
    base: MoneyText
    amount: MoneyText


class QuoteTotalsOut(BaseModel):
    """Totales de una versión, del dominio. Con el IVA pendiente no hay cuota ni total."""

    base: MoneyText
    vat_status: VatStatusValue
    vat_pending_reason: VatPendingReasonValue | None = Field(
        description="Qué falta para decidir el tipo: el destinatario o la vivienda."
    )
    works_rate: RatePercentText | None = Field(description="Tipo de la obra (RN-F-13).")
    rate_reasons: list[VatRateReasonValue] = Field(description="Por qué la obra no va al 10 %.")
    breakdown: list[TaxRowOut]
    tax: MoneyText | None
    total: MoneyText | None
    unpriced_lines: int
    material_share_pct: str | None = Field(description="Peso del material, con dos decimales.")
    material_near_limit: bool = Field(description="Al 10 %, el material ya llega al 35 %.")


class MissingDataOut(BaseModel):
    field: MissingFieldValue
    line_id: UUID | None


class QuoteVersionOut(BaseModel):
    id: UUID
    version: int
    state: VersionStateValue
    subject: str | None
    conditions: str | None
    validity_days: int
    valid_until: date | None = Field(description="Solo de una versión enviada (D1).")
    recipient_type: RecipientTypeValue | None
    dwelling_over_two_years: bool | None
    created_at: datetime
    sent_at: datetime | None
    lines: list[QuoteLineOut]
    totals: QuoteTotalsOut
    missing_send_data: list[MissingDataOut] = Field(
        description="Lo que falta para enviar esta versión; vacío si se puede."
    )


class QuoteVersionSummaryOut(BaseModel):
    version: int
    state: VersionStateValue
    created_at: datetime
    sent_at: datetime | None
    valid_until: date | None
    base: MoneyText
    total: MoneyText | None


class QuoteSendSummaryOut(BaseModel):
    """Lo que enseña la hoja de confirmación antes de enviar. No cambia nada."""

    number: str
    version: int
    lock_version: int
    customer_name: str
    base: MoneyText
    total: MoneyText | None = Field(description="Sin los datos del IVA de la obra, null.")
    vat_status: VatStatusValue
    valid_until: date = Field(description="Hasta cuándo vale si se envía hoy.")
    demo: bool = Field(description="El PDF lleva la marca «Documento de demostración».")
    missing: list[MissingDataOut] = Field(
        description="Lo que daría el 422 de `POST /send`; `issuer` si no hay «Mis datos»."
    )


class QuoteCustomerOut(BaseModel):
    id: UUID
    name: str


class QuoteOut(BaseModel):
    """Un presupuesto con su versión actual completa y la lista de sus versiones."""

    id: UUID
    number: str
    status: QuoteStatusValue
    customer: QuoteCustomerOut
    created_at: datetime
    lock_version: int = Field(
        description="Se devuelve tal cual al cambiarlo; si otro lo guardó antes, 409."
    )
    has_unsent_version: bool
    in_force_version: int | None = Field(
        description="La última versión enviada (la que vio el cliente), o `null`."
    )
    current_version: QuoteVersionOut
    versions: list[QuoteVersionSummaryOut]


class QuoteSummaryOut(BaseModel):
    """Una tarjeta del listado."""

    id: UUID
    number: str
    status: QuoteStatusValue
    customer: QuoteCustomerOut
    subject: str | None
    version: int
    created_at: datetime
    sent_at: datetime | None
    valid_until: date | None
    base: MoneyText
    total: MoneyText | None
    vat_status: VatStatusValue
    unpriced_lines: int
    has_unsent_version: bool
    lock_version: int


class QuoteCountsOut(BaseModel):
    """Cuántos hay de cada estado con la búsqueda pedida (sin el filtro de estado)."""

    draft: int
    sent: int
    accepted: int
    rejected: int
    expired: int
    partially_invoiced: int
    invoiced: int


class QuotePageOut(BaseModel):
    items: list[QuoteSummaryOut]
    next_cursor: str | None
    counts: QuoteCountsOut


class MissingSendDataProblem(Problem):
    """422 `/problemas/faltan-datos-para-enviar`: un `Problem` con lo que falta (D5)."""

    type: Literal["/problemas/faltan-datos-para-enviar"]
    status: Literal[422]
    missing: list[MissingDataOut]


# ------------------------------------------------------------------ entrada


class QuoteLineIn(_Input):
    id: UUID | None = Field(
        default=None, description="La de una línea que ya está; `null` en una nueva."
    )
    description: str = Field(
        min_length=1, max_length=MAX_LINE_DESCRIPTION_LENGTH, pattern=VISIBLE_TEXT
    )
    quantity: QuantityText
    unit: str | None = Field(default=None, max_length=MAX_UNIT_LENGTH)
    unit_price: MoneyText | None = Field(
        default=None, description="Sin precio, `null`; un 0 es un precio (RN-06)."
    )
    discount_pct: PercentText | None = None
    is_material: bool = False
    outside_works: bool = False
    catalog_item_id: UUID | None = Field(
        default=None,
        description="En una nueva, el concepto del catálogo del que sale: con su precio de "
        "referencia, la línea lo cita; con otro, queda a mano con la propuesta sustituida. "
        "Con `use_proposal`, en una nueva o en una que ya está, es el concepto del catálogo "
        "que se tiene en cuenta.",
    )
    use_proposal: bool = Field(
        default=False,
        description="Pide el precio que propone el servidor para el concepto (`description`) y "
        "la unidad de la línea, con la misma regla que `GET /api/prices/proposal` (catálogo > "
        "mediana del histórico, ADR-023). El servidor calcula el precio, la mediana y su rango: "
        "`unit_price` va a `null`. Sin propuesta (menos de 3 muestras, RN-07), la línea queda "
        "sin precio (`price_source.kind = none`). En una nueva o en una que ya está; sustituye "
        "el precio y el origen que tuviera, también el rastro de un cambio a mano.",
    )

    @model_validator(mode="after")
    def _proposal_without_price(self) -> Self:
        if self.use_proposal and self.unit_price is not None:
            msg = "Con `use_proposal`, `unit_price` va a null: el precio lo pone el servidor."
            raise ValueError(msg)
        return self


class QuoteContentIn(_Input):
    subject: str | None = Field(default=None, max_length=MAX_SUBJECT_LENGTH)
    conditions: str | None = Field(default=None, max_length=MAX_CONDITIONS_LENGTH)
    validity_days: int = Field(default=DEFAULT_VALIDITY_DAYS, ge=1, le=MAX_VALIDITY_DAYS)
    recipient_type: RecipientTypeValue | None = None
    dwelling_over_two_years: bool | None = None
    lines: list[QuoteLineIn] = Field(default_factory=list, max_length=MAX_QUOTE_LINES)


class QuoteCreateIn(QuoteContentIn):
    customer_id: UUID


class QuoteDraftIn(QuoteContentIn):
    lock_version: int = Field(ge=0)


class QuoteLockIn(_Input):
    lock_version: int = Field(ge=0, description="El `lock_version` que se leyó.")


class QuoteDuplicateIn(_Input):
    customer_id: UUID | None = Field(
        default=None, description="Otro cliente; sin él, el mismo del original."
    )


# ------------------------------------------------------------------ catálogo


class CatalogItemOut(BaseModel):
    id: UUID
    concept: str
    unit: str
    reference_price: MoneyText | None
    is_material: bool
    origin: Literal["manual", "history"]
    status: Literal["active", "archived"]
    archived_at: datetime | None
    created_at: datetime


class CatalogItemIn(_Input):
    concept: str = Field(min_length=1, max_length=MAX_CONCEPT_LENGTH)
    unit: str = Field(min_length=1, max_length=MAX_UNIT_LENGTH)
    reference_price: MoneyText = Field(description="Precio de referencia sin IVA, mayor que 0.")
    is_material: bool = False


class CatalogItemListOut(BaseModel):
    items: list[CatalogItemOut]


class CatalogSuggestionOut(BaseModel):
    """Un concepto frecuente del histórico que aún no está en el catálogo (§9.4, D9)."""

    concept: str = Field(description="Como lo escribiste la última vez.")
    unit: str | None = Field(
        description="Como la escribiste la última vez; `null` si ninguna línea la trae (las "
        "facturas emitidas no la guardan): se elige al aceptar."
    )
    reference_price: MoneyText = Field(description="La mediana sin atípicos (RN-07).")
    sample_count: int = Field(description="Muestras que cuentan, 3 o más.")
    min: MoneyText
    max: MoneyText
    excluded_count: int = Field(description="Muestras excluidas por atípicas.")


class CatalogSuggestionListOut(BaseModel):
    items: list[CatalogSuggestionOut] = Field(
        description="De la que más se repite a la que menos; como mucho 20."
    )


class CatalogSuggestionAcceptIn(_Input):
    concept: str = Field(
        min_length=1, max_length=MAX_CONCEPT_LENGTH, description="El `concept` de la sugerencia."
    )
    unit: str = Field(
        min_length=1,
        max_length=MAX_UNIT_LENGTH,
        description="La `unit` de la sugerencia o, si era `null`, la que elige el usuario.",
    )


class CatalogSuggestionDismissIn(_Input):
    concept: str = Field(
        min_length=1, max_length=MAX_CONCEPT_LENGTH, description="El `concept` de la sugerencia."
    )
    unit: str | None = Field(
        default=None,
        max_length=MAX_UNIT_LENGTH,
        description="La `unit` de la sugerencia; `null` descarta el concepto con cualquier unidad.",
    )


# ------------------------------------------------------------------ clientes


class CustomerSummaryOut(BaseModel):
    id: UUID
    name: str
    has_tax_id: bool
    has_address: bool


class CustomerListOut(BaseModel):
    items: list[CustomerSummaryOut]


class CustomerIn(_Input):
    name: str = Field(min_length=1, max_length=MAX_PARTY_NAME_LENGTH)
    tax_id: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=MAX_ADDRESS_LENGTH)


class CustomerUpdateIn(_Input):
    """La edición manda los tres datos: un campo que falta no borra nada por descuido."""

    name: str = Field(min_length=1, max_length=MAX_PARTY_NAME_LENGTH)
    tax_id: str | None = Field(max_length=20)
    address: str | None = Field(max_length=MAX_ADDRESS_LENGTH)
    lock_version: int = Field(ge=0, description="El `lock_version` que se leyó.")


# ------------------------------------------------------------------ precio habitual


class UsualPriceValueOut(BaseModel):
    median: MoneyText
    min: MoneyText
    max: MoneyText
    sample_count: int
    excluded_count: int
    reliable: bool = Field(description="RN-07: con menos de 3 muestras no se propone solo.")


class UsualPriceSampleOut(BaseModel):
    source_kind: Literal[
        "factura_emitida", "presupuesto", "factura_historica", "presupuesto_historico"
    ]
    source_id: UUID
    number: str
    issue_date: date
    description: str
    unit_price: MoneyText
    quantity: QuantityText | None
    unit: str | None
    outlier: bool


class UsualPriceOut(BaseModel):
    price: UsualPriceValueOut | None = Field(description="`null` sin muestras.")
    samples: list[UsualPriceSampleOut]
    samples_truncated: bool
    capped: bool


class PriceProposalOut(BaseModel):
    """El precio que el servidor propone para una línea y de dónde sale (RN-06, ADR-023)."""

    unit_price: MoneyText | None = Field(description="Sin origen, `null` (RN-06).")
    price_source: PriceSourceOut = Field(
        description="La misma forma que el origen de una línea; `reference_number` va a `null`."
    )
    usual: UsualPriceValueOut | None = Field(
        description="La mediana de las muestras que cuentan, gane o no; `null` sin muestras. "
        "Con `reliable` falso faltan muestras para proponerla (RN-07)."
    )
    considered_samples: int = Field(
        description="Muestras de la ventana y la unidad antes de quitar los atípicos."
    )
    needs_more_samples: bool = Field(
        description="Sin precio porque hay muestras, pero menos de 3 que cuenten (RN-07)."
    )
    unit_mismatch: list[Literal["catalog", "similar_quote"]] = Field(
        description="Orígenes preferentes que no se usaron porque su unidad no es la de la línea."
    )
