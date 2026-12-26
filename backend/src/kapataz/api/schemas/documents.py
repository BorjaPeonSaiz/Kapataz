"""Esquemas de la API de la ingesta. No exponen entidades del dominio (ADR-002).

Importes, cantidades y porcentajes viajan como **cadenas** decimales con punto
(``"1210.00"``, ``"2.5"``, ``"21"``), nunca como números JSON: un número JSON
se lee como ``float`` en el navegador y aquí (RN-01). La API los convierte a
``Decimal`` y el dominio los valida.

La extracción se enseña y se corrige con la misma forma (``ExtractionValues``):
la pantalla de revisión carga los valores en el formulario y manda el
formulario entero al corregir. La confianza y la posición de cada campo van
aparte (``fields``), por la ruta del campo (``lines[2].amount``).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.domain.documents.extraction import (
    MAX_LINES,
    MAX_SUBJECT_LENGTH,
    MAX_TAX_ID_LENGTH,
    MAX_TEXT_LENGTH,
    MAX_VAT_ROWS,
)
from kapataz.domain.documents.review import ReviewReasonCode

DocumentStatusValue = Literal[
    "uploaded", "read", "needs_review", "ready", "approved", "discarded", "excluded", "failed"
]
ExtractableKindValue = Literal[
    "factura", "presupuesto", "factura_proveedor", "albaran_proveedor", "oferta_proveedor"
]
DocumentKindValue = Literal[ExtractableKindValue, "otro"]
OtherKindValue = Literal[
    "carta_comunidad",
    "hoja_de_pedido",
    "parte_de_trabajo",
    "desconocido",
]
FailureValue = Literal[
    "encrypted",
    "unreadable",
    "too_large",
    "pseudonymization_failed",
    "ai_unavailable",
    "ai_limit_reached",
    "invalid_extraction",
    "internal",
    "photo_unreadable",
    "photo_too_large",
    "photo_invalid",
]
OriginValue = Literal["pdf", "scan", "photo"]
ReviewReasonCodeValue = Literal[
    "linea_no_cuadra",
    "base_no_cuadra",
    "cuota_iva_no_cuadra",
    "retencion_no_cuadra",
    "total_no_cuadra",
    "garantia_no_cuadra",
    "liquido_no_cuadra",
    "falta_nif_cliente",
    "nif_no_valido",
    "falta_dato",
    "confianza_baja",
    "contenido_sospechoso",
    "emisor_dudoso",
    "posible_duplicado",
]
IssuerDoubtValue = Literal[
    "no_professional_tax_id",
    "issuer_tax_id_missing",
    "issuer_tax_id_not_valid",
    "issuer_is_not_professional",
    "issuer_is_professional",
    "recipient_is_not_professional",
    "recipient_is_professional",
]
SeverityValue = Literal["blocking", "needs_acknowledgment", "informative"]
ConfidenceValue = Literal["high", "medium", "low"]

# Importe con signo y hasta dos decimales; Money comprueba el máximo (ADR-009).
MoneyText = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]{0,7})(\.[0-9]{1,2})?$")]
# Precio unitario: hasta cuatro decimales en un documento de un proveedor (R9b-04).
PriceText = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]{0,7})(\.[0-9]{1,4})?$")]
# Cantidad de hasta tres decimales y porcentaje de hasta dos; el dominio, el rango.
QuantityText = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,5})(\.[0-9]{1,3})?$")]
PercentText = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,2})(\.[0-9]{1,2})?$")]
PrintedText = Annotated[str, Field(max_length=MAX_TEXT_LENGTH)]
PrintedTaxId = Annotated[str, Field(max_length=MAX_TAX_ID_LENGTH + 10)]
SubjectText = Annotated[str, Field(max_length=MAX_SUBJECT_LENGTH)]


def decimal_text(value: Decimal) -> str:
    """Decimal sin ceros sobrantes ni exponente: 21, 2.5, 0.75."""
    return format(value.normalize(), "f")


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- listado


class DocumentCardOut(BaseModel):
    """Lo leído del documento, para reconocerlo sin abrirlo (``docs/10`` §5)."""

    extraction_id: UUID = Field(
        description="La extracción que resume; se manda al confirmar desde la tarjeta."
    )
    issuer: str | None
    number: str | None
    issue_date: date | None
    total: MoneyText | None = Field(description="Total impreso.")


class DocumentSummaryOut(BaseModel):
    """Un documento del listado: estado, motivos de descarte o de fallo y cuántos avisos tiene.

    Un documento excluido conserva el motivo de descarte o de fallo con el que
    llegó, para enseñarlo y para volver a ese estado al reabrirlo.
    """

    id: UUID
    filename: str
    status: DocumentStatusValue
    origin: OriginValue = Field(
        description=(
            "Cómo llegó: `pdf`, `scan` (un PDF cuyo texto salió del OCR) o `photo` (fotos "
            "convertidas en PDF en el servidor, RF-IN-10)."
        )
    )
    kind: DocumentKindValue | None
    uploaded_at: datetime
    approved_at: datetime | None
    discarded_as: OtherKindValue | None = Field(
        description="Qué es un documento descartado (RF-IN-02), también si después se excluyó."
    )
    discard_reason: str | None = Field(description="Motivo visible del descarte.")
    failure: FailureValue | None = Field(
        description="Por qué falló el documento, también si después se excluyó."
    )
    failure_message: str | None
    failure_retriable: bool | None = Field(
        description=(
            "Si el motivo del fallo admite reintentarlo a mano. Solo se reintenta en "
            "estado `failed`: un excluido se reabre antes."
        )
    )
    review_reason_count: int = Field(
        ge=0,
        description=(
            "Cuántos motivos de revisión tiene (RF-IN-05), los mismos que `review_reasons` del "
            "detalle; 0 sin extracción."
        ),
    )
    card: DocumentCardOut | None = Field(description="`null` sin extracción.")
    quick_confirm: bool = Field(
        description=(
            "Si se puede aprobar desde el listado, sin abrirlo (RF-IN-06): un PDF con texto y "
            "sin ningún motivo de revisión."
        )
    )


class DocumentPageOut(BaseModel):
    items: list[DocumentSummaryOut]
    next_cursor: str | None = Field(
        description="Se pasa como `cursor` para pedir la página siguiente; null si no hay más."
    )


# ---------------------------------------------------------------- extracción


class PartyValues(_Input):
    name: PrintedText | None = None
    tax_id: PrintedTaxId | None = None
    address: PrintedText | None = None


class LineValues(_Input):
    concept: PrintedText | None = None
    item_reference: PrintedText | None = Field(
        default=None,
        description=(
            "Referencia del artículo. Solo en documentos de un proveedor; en uno propio se ignora."
        ),
    )
    quantity: QuantityText | None = None
    unit: PrintedText | None = None
    unit_price: PriceText | None = Field(
        default=None,
        description="Hasta dos decimales en un documento propio y cuatro en uno de proveedor.",
    )
    discount: PercentText | None = None
    amount: MoneyText | None = None
    vat_rate: PercentText | None = None


class VatRowValues(_Input):
    rate: PercentText | None = Field(
        default=None, description="Null con inversión del sujeto pasivo."
    )
    base: MoneyText | None = None
    amount: MoneyText | None = None


class ExtractionValues(_Input):
    """Lo que pone el documento, campo a campo. Null: el documento no lo trae.

    En un documento de un proveedor, ``issuer`` es el proveedor y ``customer``, el profesional.

    ``total`` es el total impreso (base + cuota − retención de IRPF) y
    ``amount_due``, el líquido a percibir (total − garantía).
    """

    issuer: PartyValues = Field(default_factory=PartyValues)
    customer: PartyValues = Field(default_factory=PartyValues)
    number: PrintedText | None = None
    issue_date: date | None = None
    valid_until: date | None = Field(default=None, description="Solo presupuestos.")
    due_date: date | None = Field(default=None, description="Solo facturas.")
    lines: list[LineValues] = Field(default_factory=list, max_length=MAX_LINES)
    vat_breakdown: list[VatRowValues] = Field(default_factory=list, max_length=MAX_VAT_ROWS)
    reverse_charge: bool | None = None
    withholding_rate: PercentText | None = None
    withholding_amount: MoneyText | None = None
    guarantee_rate: PercentText | None = None
    guarantee_amount: MoneyText | None = None
    total: MoneyText | None = None
    amount_due: MoneyText | None = None
    subject: SubjectText | None = Field(
        default=None,
        description=(
            "Asunto del trabajo tal como se imprime («Trabajo:», «Obra:», «Asunto:»). "
            "Al corregir se guarda con un solo espacio entre palabras."
        ),
    )


class CorrectionRequest(ExtractionValues):
    """La extracción entera corregida y, si el usuario la ha elegido, la clase del documento."""

    kind: ExtractableKindValue | None = Field(
        default=None,
        description=(
            "La clase que elige el usuario, aunque sea la misma: resuelve un emisor dudoso "
            "(RN-14). Null: no la ha tocado."
        ),
    )


class FieldLocationOut(BaseModel):
    """Caja del campo en el PDF: página desde 1 y puntos PDF desde arriba a la izquierda."""

    page: int
    x0: int
    top: int
    x1: int
    bottom: int


class FieldOut(BaseModel):
    path: str = Field(description="Ruta del campo: `customer.tax_id`, `lines[2].amount`…")
    label: str
    confidence: ConfidenceValue
    location: FieldLocationOut | None


class ExtractionOut(BaseModel):
    id: UUID
    origin: Literal["model", "review"]
    kind: ExtractableKindValue
    created_at: datetime
    values: ExtractionValues
    fields: list[FieldOut] = Field(
        description=(
            "Confianza y posición de cada campo. `subject` falta si la extracción no leyó el "
            "asunto (las anteriores a que existiera); no es lo mismo que leído y sin valor."
        )
    )


class ReviewReasonOut(BaseModel):
    """Motivo de revisión (RF-IN-05). ``printed`` y ``expected`` solo en las cuentas."""

    code: ReviewReasonCodeValue
    severity: SeverityValue
    detail: str
    field: str | None
    printed: str | None
    expected: str | None
    difference: str | None


class SuspiciousContentOut(BaseModel):
    source: Literal["text", "ocr", "metadata"]
    page: int | None


class CustomerOut(BaseModel):
    id: UUID
    name: str
    tax_id: str | None
    address: str | None
    lock_version: int


class SupplierOut(BaseModel):
    id: UUID
    name: str
    tax_id: str | None = Field(description="Puede ser extranjero (RF-CM-02).")
    address: str | None


class DocumentDetailOut(DocumentSummaryOut):
    text_source: Literal["pdf_text", "ocr"] | None
    review_reasons: list[ReviewReasonOut]
    suspicious_content: list[SuspiciousContentOut]
    extraction: ExtractionOut | None
    customer: CustomerOut | None = Field(
        description="Cliente con el que se enlazó al aprobar (RF-IN-08)."
    )
    supplier: SupplierOut | None = Field(
        description="Proveedor con el que se enlazó la compra al aprobar (RF-CM-02)."
    )
    issuer_doubt: IssuerDoubtValue | None = Field(
        description=(
            "Por qué no está claro si es propio o de un proveedor (RN-14). Se resuelve "
            "eligiendo la clase al corregir."
        )
    )
    duplicate_of: UUID | None = Field(
        description=(
            "Otro documento con el mismo emisor, número y fecha (RF-IN-05). Si no es el mismo, se "
            "acepta el motivo `posible_duplicado` al aprobar."
        )
    )


# ---------------------------------------------------------------- acciones


class ApproveRequest(_Input):
    acknowledged: list[ReviewReasonCodeValue] = Field(
        default_factory=list,
        max_length=len(ReviewReasonCode),
        description="Motivos que se aceptan tal como están («Mantener el total tal como está»).",
    )
    customer_id: UUID | None = Field(
        default=None,
        description=(
            "Cliente existente con el que enlazar (fusión propuesta confirmada). Null: el del "
            "NIF del documento o uno nuevo. Solo en un documento propio."
        ),
    )
    supplier_id: UUID | None = Field(
        default=None,
        description="Como `customer_id`, con el proveedor. Solo en un documento de un proveedor.",
    )
    quick_extraction_id: UUID | None = Field(
        default=None,
        description=(
            "Para confirmar desde el listado, sin abrirlo: el `card.extraction_id` que se ha "
            "enseñado. Si el documento ya no admite la confirmación rápida o su extracción es "
            "otra, 409 `/problemas/confirmacion-rapida-no-admitida`."
        ),
    )


class ReclassifyRequest(_Input):
    kind: ExtractableKindValue


class CustomerCandidatesOut(BaseModel):
    """RF-IN-08: el cliente con el mismo NIF y los parecidos por nombre."""

    same_tax_id: CustomerOut | None
    similar: list[CustomerOut]


class SupplierCandidatesOut(BaseModel):
    """RF-CM-02: el proveedor con el mismo NIF y los parecidos por nombre."""

    same_tax_id: SupplierOut | None
    similar: list[SupplierOut]


# ---------------------------------------------------------------- subida


class ImportedOut(BaseModel):
    outcome: Literal["imported"] = "imported"
    filename: str
    document: DocumentSummaryOut


class AlreadyImportedOut(BaseModel):
    """RF-IN-07: ese PDF ya estaba en la cuenta; no se ha duplicado."""

    outcome: Literal["duplicate"] = "duplicate"
    filename: str
    existing_document_id: UUID
    existing_uploaded_at: datetime


class RejectedOut(BaseModel):
    outcome: Literal["rejected"] = "rejected"
    filename: str
    type: str = Field(description="Tipo del problema: `/problemas/no-es-un-pdf`…")
    title: str


UploadItemOut = Annotated[
    ImportedOut | AlreadyImportedOut | RejectedOut, Field(discriminator="outcome")
]


class UploadOut(BaseModel):
    """Un resultado por fichero, en el orden en que se subieron."""

    items: list[UploadItemOut]


class PhotoNoticeOut(BaseModel):
    """El aviso de que la foto no sustituye al papel (``docs/10`` §3.1, C2)."""

    pending: bool = Field(
        description="Si toca enseñarlo: la cuenta no ha subido aún ninguna foto de un documento."
    )


# ---------------------------------------------------------------- progreso por SSE


class DocumentProgressOut(BaseModel):
    """Evento `document` del SSE: solo identificadores y estado."""

    id: UUID
    status: DocumentStatusValue
    kind: DocumentKindValue | None
    discarded_as: OtherKindValue | None
    failure: FailureValue | None
