"""Conversión entre ``Extraction`` y las filas de ``extraction_fields`` (ADR-017).

Un campo por ruta de ``Extraction.fields`` (``customer.tax_id``,
``lines[2].amount``), también los que el documento no trae: un valor ausente
con confianza alta («seguro que no está impreso») no es lo mismo que uno con
confianza baja («no he sabido leerlo»), y las dos cosas se guardan.

El valor va en texto canónico y su tipo lo da la ruta: importe con dos
decimales y punto, y precio con dos a cuatro (por ``money.py``, el único
conversor de importes), cantidad y porcentaje como decimal sin ceros sobrantes,
fecha ISO y ``true`` o ``false``. Cualquier otra forma al leer es un dato corrupto y falla.

El asunto (``subject``, migración 0014) y la referencia del artículo de cada
línea (``item_reference``, solo de un proveedor) son los campos que pueden
faltar: las extracciones guardadas antes no tienen su fila, y las de un
extractor que no los lee tampoco. Sin fila, son None («sin leer»), que no es lo
mismo que una fila sin valor. Las extracciones solo se insertan y
guardan cuántos campos tienen, así que no se les añade la fila después.
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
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
)
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.infrastructure.persistence.money import (
    money_to_text,
    text_to_money,
    text_to_unit_price,
)


class CorruptExtractionError(ValueError):
    """Las filas guardadas no forman una extracción: falta un campo o un valor no es canónico."""


@dataclass(frozen=True, slots=True)
class FieldRecord:
    """Una fila de ``extraction_fields`` sin la cuenta ni la extracción."""

    path: str
    value: str | None
    confidence: str
    location: FieldLocation | None


_DECIMAL_TEXT = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]*[1-9])?$")
_INDEXED = re.compile(r"^(lines|vat_breakdown)\[(0|[1-9][0-9]*)\]\.([a-z_]+)$")

_LINE_PARSERS: Mapping[str, Callable[[str], object]] = {
    "concept": str,
    "quantity": lambda text: Quantity(_decimal(text)),
    "unit": str,
    "unit_price": text_to_unit_price,
    "discount": lambda text: Percentage(_decimal(text)),
    "amount": text_to_money,
    "vat_rate": lambda text: Percentage(_decimal(text)),
}
_VAT_ROW_PARSERS: Mapping[str, Callable[[str], object]] = {
    "rate": lambda text: Percentage(_decimal(text)),
    "base": text_to_money,
    "amount": text_to_money,
}


def _bool(text: str) -> bool:
    if text not in {"true", "false"}:
        msg = "Un booleano se guarda como true o false."
        raise CorruptExtractionError(msg)
    return text == "true"


def _date(text: str) -> date:
    parsed = date.fromisoformat(text)
    if parsed.isoformat() != text:
        msg = "Una fecha se guarda en ISO (AAAA-MM-DD)."
        raise CorruptExtractionError(msg)
    return parsed


def _decimal(text: str) -> Decimal:
    if not _DECIMAL_TEXT.fullmatch(text):
        msg = "Un decimal se guarda sin ceros sobrantes."
        raise CorruptExtractionError(msg)
    return Decimal(text)


_PARSERS: Mapping[str, Callable[[str], object]] = {
    **{f"{who}.{part}": str for who in ("issuer", "customer") for part in ("name", "address")},
    "issuer.tax_id": str,
    "customer.tax_id": str,
    "number": str,
    "issue_date": _date,
    "valid_until": _date,
    "due_date": _date,
    "reverse_charge": _bool,
    "withholding_rate": lambda text: Percentage(_decimal(text)),
    "withholding_amount": text_to_money,
    "guarantee_rate": lambda text: Percentage(_decimal(text)),
    "guarantee_amount": text_to_money,
    "total": text_to_money,
    "amount_due": text_to_money,
    SUBJECT_PATH: str,
}


def value_to_text(value: object) -> str | None:
    """Texto canónico de un valor extraído (None si el documento no lo trae)."""
    match value:
        case None:
            return None
        case bool():
            return "true" if value else "false"
        case Money():
            return money_to_text(value)
        case Quantity() | Percentage():
            return format(value.value.normalize(), "f")
        case date():
            return value.isoformat()
        case str() | UnitPrice():
            return str(value)
        case _:  # pragma: no cover - Extraction solo tiene estos tipos
            msg = f"Tipo de campo sin conversión: {type(value).__name__}."
            raise TypeError(msg)


def to_records(extraction: Extraction) -> tuple[FieldRecord, ...]:
    return tuple(
        FieldRecord(
            path=field.path,
            value=value_to_text(field.extracted.value),
            confidence=field.extracted.confidence.value,
            location=field.extracted.location,
        )
        for field in extraction.fields()
    )


class _Fields:
    """Las filas de una extracción por ruta, para reconstruirla."""

    def __init__(self, records: Iterable[FieldRecord]) -> None:
        self._by_path = {record.path: record for record in records}
        self._used: set[str] = set()

    def get(self, path: str, parse: Callable[[str], object]) -> Extracted[Any]:
        record = self._by_path.get(path)
        if record is None:
            msg = f"Falta el campo {path} de la extracción."
            raise CorruptExtractionError(msg)
        self._used.add(path)
        try:
            value = None if record.value is None else parse(record.value)
        except (ValueError, InvalidOperation) as error:
            msg = f"El campo {path} no tiene un valor canónico."
            raise CorruptExtractionError(msg) from error
        return Extracted(value, Confidence(record.confidence), record.location)

    def get_optional(self, path: str, parse: Callable[[str], object]) -> Extracted[Any] | None:
        """El campo si tiene fila; None si no la tiene (un campo que nadie leyó)."""
        if path not in self._by_path:
            return None
        return self.get(path, parse)

    def count(self, prefix: str) -> int:
        indices = {
            int(match.group(2))
            for path in self._by_path
            if (match := _INDEXED.fullmatch(path)) and match.group(1) == prefix
        }
        if indices != set(range(len(indices))):
            msg = f"Las filas de {prefix} no son consecutivas."
            raise CorruptExtractionError(msg)
        return len(indices)

    def check_all_used(self) -> None:
        unknown = self._by_path.keys() - self._used
        if unknown:
            msg = f"La extracción tiene {len(unknown)} campos que no conoce."
            raise CorruptExtractionError(msg)


def from_records(
    *,
    extraction_id: ExtractionId,
    origin: str,
    kind: str,
    created_at: datetime,
    records: Iterable[FieldRecord],
) -> Extraction:
    fields = _Fields(records)

    def party(prefix: str) -> ExtractedParty:
        return ExtractedParty(
            name=fields.get(f"{prefix}.name", str),
            tax_id=fields.get(f"{prefix}.tax_id", str),
            address=fields.get(f"{prefix}.address", str),
        )

    def single(path: str) -> Extracted[Any]:
        return fields.get(path, _PARSERS[path])

    lines = tuple(
        ExtractedLine(
            **{
                name: fields.get(f"lines[{index}].{name}", parse)
                for name, parse in _LINE_PARSERS.items()
            },
            item_reference=fields.get_optional(f"lines[{index}].item_reference", str),
        )
        for index in range(fields.count("lines"))
    )
    vat_breakdown = tuple(
        ExtractedVatRow(
            **{
                name: fields.get(f"vat_breakdown[{index}].{name}", parse)
                for name, parse in _VAT_ROW_PARSERS.items()
            }
        )
        for index in range(fields.count("vat_breakdown"))
    )
    extraction = Extraction(
        id=extraction_id,
        origin=ExtractionOrigin(origin),
        created_at=created_at,
        kind=DocumentKind(kind),
        issuer=party("issuer"),
        customer=party("customer"),
        number=single("number"),
        issue_date=single("issue_date"),
        valid_until=single("valid_until"),
        due_date=single("due_date"),
        lines=lines,
        vat_breakdown=vat_breakdown,
        reverse_charge=single("reverse_charge"),
        withholding_rate=single("withholding_rate"),
        withholding_amount=single("withholding_amount"),
        guarantee_rate=single("guarantee_rate"),
        guarantee_amount=single("guarantee_amount"),
        total=single("total"),
        amount_due=single("amount_due"),
        subject=fields.get_optional(SUBJECT_PATH, _PARSERS[SUBJECT_PATH]),
    )
    fields.check_all_used()
    return extraction
