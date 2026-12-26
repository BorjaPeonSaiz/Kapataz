"""Corregir la extracción en la pantalla de revisión (RF-IN-06).

El usuario manda la extracción entera tal como la ha dejado: campos, líneas y
filas del desglose de IVA. Se guarda como una extracción **nueva**, de origen
``review``; la del modelo y las correcciones anteriores no cambian (ADR-017).
El dominio vuelve a calcular los motivos de revisión y decide si el documento
queda en revisión o listo para aprobar.

- **Confianza:** todo campo corregido lo ha mirado el usuario; va con confianza
  alta. Las reglas de confianza baja solo miran la extracción del modelo.
- **Posición en el PDF:** un campo que sigue teniendo valor conserva la caja
  que tenía en la extracción vigente con la misma ruta. Señala dónde está
  impreso ese dato, y eso no cambia porque se corrija lo que se leyó. Una
  línea añadida no tiene caja.
- **Normalización de lo que escribe el usuario:** textos sin espacios en los
  bordes (uno vacío es que no está), el asunto con ``normalize_subject`` (un
  solo espacio entre palabras) y NIF con ``normalize_printed_tax_id``
  (mayúsculas, sin espacios en blanco, puntos, guiones ni barras), que es
  como el dominio compara NIF impresos.
- **Asunto:** la corrección siempre lo fija, aunque la extracción vigente no
  lo leyera (``Extraction.subject`` None): el usuario ha visto el documento.
- **Clase:** si la corrección trae ``kind``, el usuario la ha elegido, sea o no
  la misma, y con eso resuelve un emisor dudoso (RN-14). Sin ella, el
  documento conserva la suya y se vuelven a comparar los NIF.
- **Referencia del artículo:** solo en documentos de un proveedor; al pasar uno
  a propio, se descarta.
"""

from dataclasses import dataclass
from datetime import date
from uuid import uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    check_duplicate,
    document_for_update,
    professional_tax_id,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.clock import Clock
from kapataz.domain.customers.tax_id import normalize_printed_tax_id
from kapataz.domain.documents.errors import InvalidDocumentTransitionError
from kapataz.domain.documents.extraction import (
    SUBJECT_PATH,
    Confidence,
    DocumentKind,
    Extracted,
    ExtractedLine,
    ExtractedParty,
    ExtractedVatRow,
    Extraction,
    ExtractionOrigin,
    FieldLocation,
    normalize_subject,
)
from kapataz.domain.documents.ids import ExtractionId, SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.redaction import masked_repr, name_repr, tax_id_repr


@dataclass(frozen=True, slots=True, kw_only=True)
class PartyCorrection:
    name: str | None = None
    tax_id: str | None = None
    address: str | None = None

    def __repr__(self) -> str:
        # Lo que corrige el usuario son datos de una parte: mismo criterio que
        # ``ExtractedParty`` (``domain.redaction``).
        return masked_repr(self, name=name_repr, tax_id=tax_id_repr, address=name_repr)


@dataclass(frozen=True, slots=True, kw_only=True)
class LineCorrection:
    concept: str | None = None
    quantity: Quantity | None = None
    unit: str | None = None
    unit_price: UnitPrice | None = None
    discount: Percentage | None = None
    amount: Money | None = None
    vat_rate: Percentage | None = None
    item_reference: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class VatRowCorrection:
    rate: Percentage | None = None
    base: Money | None = None
    amount: Money | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtractionCorrection:
    """La extracción tal como la deja el usuario. None: el documento no lo trae."""

    issuer: PartyCorrection
    customer: PartyCorrection
    number: str | None = None
    issue_date: date | None = None
    valid_until: date | None = None
    due_date: date | None = None
    lines: tuple[LineCorrection, ...] = ()
    vat_breakdown: tuple[VatRowCorrection, ...] = ()
    reverse_charge: bool | None = None
    withholding_rate: Percentage | None = None
    withholding_amount: Money | None = None
    guarantee_rate: Percentage | None = None
    guarantee_amount: Money | None = None
    total: Money | None = None
    amount_due: Money | None = None
    subject: str | None = None
    # La clase que elige el usuario; None, no la ha tocado.
    kind: DocumentKind | None = None

    def __repr__(self) -> str:
        # El asunto puede llevar el domicilio de la obra: como en ``Extraction``.
        # Las partes ya se ocultan en ``PartyCorrection``.
        return masked_repr(self, subject=name_repr)


class CorrectExtraction:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions

    async def execute(
        self,
        tenant_id: TenantId,
        document_id: SourceDocumentId,
        correction: ExtractionCorrection,
    ) -> SourceDocument:
        # RN-12: corregir cambia los datos de la cuenta.
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await document_for_update(uow, document_id)
            current = document.extraction
            if current is None:
                msg = f"No se puede corregir desde el estado «{document.status}»."
                raise InvalidDocumentTransitionError(msg)
            corrected = document.correct(
                _Builder(current).build(correction, ExtractionId(uuid4()), self._clock),
                professional_tax_id=await professional_tax_id(uow),
                kind_chosen=correction.kind is not None,
            )
            corrected = await check_duplicate(uow, corrected)
            await uow.documents.save(corrected)
            await uow.commit()
        return corrected


class _Builder:
    """Monta la extracción corregida, con las posiciones de la vigente por ruta."""

    def __init__(self, current: Extraction) -> None:
        self._current = current
        self._locations: dict[str, FieldLocation | None] = {
            field.path: field.extracted.location for field in current.fields()
        }

    def build(
        self, correction: ExtractionCorrection, extraction_id: ExtractionId, clock: Clock
    ) -> Extraction:
        kind = self._current.kind if correction.kind is None else correction.kind
        return Extraction(
            id=extraction_id,
            origin=ExtractionOrigin.REVIEW,
            created_at=clock.now(),
            kind=kind,
            issuer=self._party("issuer", correction.issuer),
            customer=self._party("customer", correction.customer),
            number=self._field("number", _text(correction.number)),
            issue_date=self._field("issue_date", correction.issue_date),
            valid_until=self._field("valid_until", correction.valid_until),
            due_date=self._field("due_date", correction.due_date),
            lines=tuple(
                self._line(index, line, supplier=kind.is_supplier)
                for index, line in enumerate(correction.lines)
            ),
            vat_breakdown=tuple(
                self._vat_row(index, row) for index, row in enumerate(correction.vat_breakdown)
            ),
            reverse_charge=self._field("reverse_charge", correction.reverse_charge),
            withholding_rate=self._field("withholding_rate", correction.withholding_rate),
            withholding_amount=self._field("withholding_amount", correction.withholding_amount),
            guarantee_rate=self._field("guarantee_rate", correction.guarantee_rate),
            guarantee_amount=self._field("guarantee_amount", correction.guarantee_amount),
            total=self._field("total", correction.total),
            amount_due=self._field("amount_due", correction.amount_due),
            subject=self._field(SUBJECT_PATH, _subject(correction.subject)),
        )

    def _field[T](self, path: str, value: T | None) -> Extracted[T]:
        location = self._locations.get(path) if value is not None else None
        return Extracted(value, Confidence.HIGH, location)

    def _party(self, prefix: str, party: PartyCorrection) -> ExtractedParty:
        return ExtractedParty(
            name=self._field(f"{prefix}.name", _text(party.name)),
            tax_id=self._field(f"{prefix}.tax_id", _tax_id(party.tax_id)),
            address=self._field(f"{prefix}.address", _text(party.address)),
        )

    def _line(self, index: int, line: LineCorrection, *, supplier: bool) -> ExtractedLine:
        path = f"lines[{index}]"
        return ExtractedLine(
            concept=self._field(f"{path}.concept", _text(line.concept)),
            quantity=self._field(f"{path}.quantity", line.quantity),
            unit=self._field(f"{path}.unit", _text(line.unit)),
            unit_price=self._field(f"{path}.unit_price", line.unit_price),
            discount=self._field(f"{path}.discount", line.discount),
            amount=self._field(f"{path}.amount", line.amount),
            vat_rate=self._field(f"{path}.vat_rate", line.vat_rate),
            item_reference=(
                self._field(f"{path}.item_reference", _text(line.item_reference))
                if supplier
                else None
            ),
        )

    def _vat_row(self, index: int, row: VatRowCorrection) -> ExtractedVatRow:
        path = f"vat_breakdown[{index}]"
        return ExtractedVatRow(
            rate=self._field(f"{path}.rate", row.rate),
            base=self._field(f"{path}.base", row.base),
            amount=self._field(f"{path}.amount", row.amount),
        )


def _text(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def _subject(value: str | None) -> str | None:
    return None if value is None else normalize_subject(value)


def _tax_id(value: str | None) -> str | None:
    if value is None:
        return None
    # El mismo criterio que con lo que lee el modelo: un NIF corregido tiene
    # que casar con el mismo cliente que el leído (RF-IN-08).
    return normalize_printed_tax_id(value) or None
