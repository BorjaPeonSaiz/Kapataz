"""De la salida del modelo a una ``Extraction`` del dominio (RF-IN-03, RF-IN-04, RN-02, ADR-030).

Pasos para cada campo:

1. **Restituir** los seudónimos con la tabla de equivalencias del documento
   (ADR-030). Un seudónimo que no está en la tabla (inventado por el modelo o
   sembrado en el documento) no se restituye y el campo baja a confianza
   baja (LLM05): la revisión lo enseña tal cual.
2. **Convertir** con ``Decimal`` y fechas ISO, nunca con ``float`` (RN-01). Un
   valor que no se puede representar en el dominio (un importe por encima del
   máximo, una fecha imposible, una cantidad cero) se queda vacío y con
   confianza baja: así lo mira la revisión, en vez de perder el documento.
3. **No calcular nada:** se guarda lo impreso. Las cuentas y los motivos de
   revisión los hace ``domain.documents.review`` (RN-02). La única operación es
   juntar dos filas del desglose con el mismo tipo, que el dominio no admite
   repetidas; se suman con ``Decimal`` y la fila resultante queda en
   confianza baja.

El asunto del trabajo se lee siempre (el prompt lo pide desde la versión 2):
vacío es «no está impreso», con la confianza que dé el modelo. Un asunto que
no cabe en el dominio (más de ``MAX_SUBJECT_LENGTH`` caracteres o con
caracteres de control) no hace fallar la extracción: se queda vacío y con
confianza baja, para que lo mire el usuario.

En un documento de un proveedor se guarda además la referencia de cada línea, y
el precio unitario puede llevar cuatro decimales. En uno propio, un precio con
más de dos no cabe en el histórico: se queda vacío y con confianza baja.
"""

from collections.abc import Callable, Iterable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Final

from kapataz.application.interpretation.schemas import (
    AmountField,
    DateField,
    ExtractionOutput,
    LineOutput,
    PartyOutput,
    PercentField,
    PriceField,
    QuantityField,
    TextField,
    VatRowOutput,
    YesNoField,
)
from kapataz.application.ports.pseudonymizer import ALIAS_PATTERN, AliasTable
from kapataz.domain.billing.errors import InvalidAmountError
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.tax_id import normalize_printed_tax_id
from kapataz.domain.documents.extraction import (
    MAX_LINES,
    MAX_VAT_ROWS,
    Confidence,
    DocumentKind,
    Extracted,
    ExtractedLine,
    ExtractedParty,
    ExtractedVatRow,
    Extraction,
    ExtractionOrigin,
    is_printed_tax_id,
    is_printed_text,
    is_subject_text,
    normalize_subject,
)
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.unit_price import UnitPrice

_CONFIDENCE: Final = {"alta": Confidence.HIGH, "media": Confidence.MEDIUM, "baja": Confidence.LOW}
_OFFERS: Final = frozenset({DocumentKind.QUOTE, DocumentKind.SUPPLIER_OFFER})
_INVOICES: Final = frozenset({DocumentKind.INVOICE, DocumentKind.SUPPLIER_INVOICE})
_RANK: Final = {Confidence.LOW: 0, Confidence.MEDIUM: 1, Confidence.HIGH: 2}


class ExtractionMappingError(Exception):
    """La salida no cabe en una extracción aunque se vacíen campos: demasiadas líneas o filas."""


def to_extraction(
    output: ExtractionOutput,
    *,
    kind: DocumentKind,
    aliases: AliasTable,
    extraction_id: ExtractionId,
    created_at: datetime,
) -> Extraction:
    """La extracción del modelo (``ExtractionOrigin.MODEL``), con los datos reales restituidos."""
    if kind is DocumentKind.OTHER:
        msg = "Un «otro» no se extrae."
        raise ExtractionMappingError(msg)
    lines = [line for line in output.lines if not _line_is_empty(line)]
    if len(lines) > MAX_LINES:
        msg = f"El modelo ha devuelto más de {MAX_LINES} líneas."
        raise ExtractionMappingError(msg)
    read = _Reader(aliases)
    vat_rows = _merged_rows(
        read.vat_row(row) for row in output.vat_breakdown if not _row_is_empty(row)
    )
    if len(vat_rows) > MAX_VAT_ROWS:
        msg = f"El modelo ha devuelto más de {MAX_VAT_ROWS} filas de IVA."
        raise ExtractionMappingError(msg)
    absent: Extracted[date] = Extracted(None, Confidence.HIGH)
    valid_until = read.date(output.valid_until) if kind in _OFFERS else absent
    due_date = read.date(output.due_date) if kind in _INVOICES else absent
    return Extraction(
        id=extraction_id,
        origin=ExtractionOrigin.MODEL,
        created_at=created_at,
        kind=kind,
        issuer=read.party(output.issuer),
        customer=read.party(output.customer),
        number=read.text(output.number),
        issue_date=read.date(output.issue_date),
        valid_until=valid_until,
        due_date=due_date,
        subject=read.subject(output.subject),
        lines=tuple(read.line(line, supplier=kind.is_supplier) for line in lines),
        vat_breakdown=vat_rows,
        reverse_charge=read.yes_no(output.reverse_charge),
        withholding_rate=read.percent(output.withholding.rate),
        withholding_amount=read.amount(output.withholding.amount),
        guarantee_rate=read.percent(output.guarantee.rate),
        guarantee_amount=read.amount(output.guarantee.amount),
        total=read.amount(output.total),
        amount_due=read.amount(output.amount_due),
    )


def _line_is_empty(line: LineOutput) -> bool:
    fields = (
        line.concept,
        line.item_reference,
        line.quantity,
        line.unit,
        line.unit_price,
        line.discount,
        line.amount,
        line.vat_rate,
    )
    return all(not field.value.strip() for field in fields)


def _row_is_empty(row: VatRowOutput) -> bool:
    return all(not field.value.strip() for field in (row.rate, row.base, row.amount))


class _Reader:
    """Lee cada campo restituyendo seudónimos y validando su forma."""

    def __init__(self, aliases: AliasTable) -> None:
        self._aliases = aliases

    def _restored(self, raw: str, confidence: Confidence) -> tuple[str, Confidence]:
        value = self._aliases.restore(raw.strip())
        if ALIAS_PATTERN.search(value):
            # Seudónimo desconocido: no se restituye y se marca para revisión (LLM05).
            confidence = Confidence.LOW
        # Un texto partido en varias líneas del PDF llega con saltos: se dejan espacios.
        return " ".join(value.split()), confidence

    def text(self, field: TextField) -> Extracted[str]:
        confidence = _CONFIDENCE[field.confidence]
        value, confidence = self._restored(field.value, confidence)
        if not value:
            return Extracted(None, confidence)
        if not is_printed_text(value):
            # Ya va sin bordes ni vacío: solo puede ser demasiado largo.
            return Extracted(None, Confidence.LOW)
        return Extracted(value, confidence)

    def subject(self, field: TextField) -> Extracted[str]:
        confidence = _CONFIDENCE[field.confidence]
        restored, confidence = self._restored(field.value, confidence)
        # ``_restored`` ya junta los espacios; ``normalize_subject`` es la forma
        # canónica del dominio y se aplica igual para no depender de ello.
        value = normalize_subject(restored)
        if value is None:
            return Extracted(None, confidence)
        if not is_subject_text(value):
            # Demasiado largo o con caracteres de control: no se guarda a
            # medias ni se recorta; lo revisa el usuario.
            return Extracted(None, Confidence.LOW)
        return Extracted(value, confidence)

    def tax_id(self, field: TextField) -> Extracted[str]:
        confidence = _CONFIDENCE[field.confidence]
        value, confidence = self._restored(field.value, confidence)
        if not value:
            return Extracted(None, confidence)
        normalized = normalize_printed_tax_id(value)
        if not is_printed_tax_id(normalized):
            return Extracted(None, Confidence.LOW)
        return Extracted(normalized, confidence)

    def party(self, party: PartyOutput) -> ExtractedParty:
        return ExtractedParty(
            name=self.text(party.name),
            tax_id=self.tax_id(party.tax_id),
            address=self.text(party.address),
        )

    def amount(self, field: AmountField) -> Extracted[Money]:
        return _parsed(field.value, field.confidence, lambda value: Money(Decimal(value)))

    def price(self, field: PriceField, *, supplier: bool) -> Extracted[UnitPrice]:
        price = _parsed(field.value, field.confidence, lambda value: UnitPrice(Decimal(value)))
        if price.value is not None and not supplier and not price.value.is_whole_cents:
            return Extracted(None, Confidence.LOW)
        return price

    def percent(self, field: PercentField) -> Extracted[Percentage]:
        return _parsed(field.value, field.confidence, lambda value: Percentage(Decimal(value)))

    def quantity(self, field: QuantityField) -> Extracted[Quantity]:
        return _parsed(field.value, field.confidence, lambda value: Quantity(Decimal(value)))

    def date(self, field: DateField) -> Extracted[date]:
        return _parsed(field.value, field.confidence, date.fromisoformat)

    def yes_no(self, field: YesNoField) -> Extracted[bool]:
        confidence = _CONFIDENCE[field.confidence]
        if field.value == "":
            return Extracted(None, confidence)
        return Extracted(field.value == "si", confidence)

    def line(self, line: LineOutput, *, supplier: bool) -> ExtractedLine:
        return ExtractedLine(
            concept=self.text(line.concept),
            quantity=self.quantity(line.quantity),
            unit=self.text(line.unit),
            unit_price=self.price(line.unit_price, supplier=supplier),
            discount=self.percent(line.discount),
            amount=self.amount(line.amount),
            vat_rate=self.percent(line.vat_rate),
            item_reference=self.text(line.item_reference) if supplier else None,
        )

    def vat_row(self, row: VatRowOutput) -> ExtractedVatRow:
        return ExtractedVatRow(
            rate=self.percent(row.rate), base=self.amount(row.base), amount=self.amount(row.amount)
        )


def _parsed[T](raw: str, label: str, parse: Callable[[str], T]) -> Extracted[T]:
    confidence = _CONFIDENCE[label]
    value = raw.strip()
    if not value:
        return Extracted(None, confidence)
    try:
        return Extracted(parse(value), confidence)
    except (InvalidOperation, InvalidAmountError, ValueError):
        # Bien formado según el esquema pero imposible en el dominio.
        return Extracted(None, Confidence.LOW)


def _merged_rows(rows: Iterable[ExtractedVatRow]) -> tuple[ExtractedVatRow, ...]:
    """Una fila por tipo de IVA: dos filas impresas con el mismo tipo se juntan en una."""
    merged: dict[Percentage | None, ExtractedVatRow] = {}
    for row in rows:
        key = row.rate.value
        previous = merged.get(key)
        merged[key] = row if previous is None else _joined(previous, row)
    return tuple(merged.values())


def _joined(first: ExtractedVatRow, second: ExtractedVatRow) -> ExtractedVatRow:
    return ExtractedVatRow(
        rate=Extracted(first.rate.value, _lowest(first.rate, second.rate)),
        base=_sum(first.base, second.base),
        amount=_sum(first.amount, second.amount),
    )


def _sum(first: Extracted[Money], second: Extracted[Money]) -> Extracted[Money]:
    if first.value is None or second.value is None:
        return Extracted(None, Confidence.LOW)
    try:
        return Extracted(first.value + second.value, Confidence.LOW)
    except InvalidAmountError:
        return Extracted(None, Confidence.LOW)


def _lowest(*fields: Extracted[object]) -> Confidence:
    return min((field.confidence for field in fields), key=_RANK.__getitem__)
