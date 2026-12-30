"""Los documentos importados de ejemplo: su PDF y lo que pone, ya en el dominio.

La extracción no sale de ninguna IA: es lo impreso en cada PDF, con la forma de
la verdad de referencia de ``evals/`` (ADR-017, ADR-020).

La traducción del total es la del dominio: ``Extraction.total`` es el total
impreso (base + cuota − IRPF) y el histórico deriva de él ``total_amount``
(base + cuota), ``collectible`` y ``amount_due`` (ADR-020, decisión 4).
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final
from uuid import uuid4

from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.documents.extraction import (
    Confidence,
    DocumentKind,
    Extracted,
    ExtractedLine,
    ExtractedParty,
    ExtractedVatRow,
    Extraction,
    ExtractionOrigin,
)
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.review import ReviewReasonCode, review_reasons
from kapataz.domain.documents.source_document import OtherDocumentKind, TextSource
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.infrastructure.demo.json_fields import (
    DemoDataError,
    Json,
    day,
    decimal,
    flag,
    items,
    mapping,
    mapping_or_empty,
    money,
    optional_text,
    percentage,
    shape,
    text,
)

# Dentro de la carpeta de los PDF (``samples/``): nada fuera de ella ni con otro nombre.
_PDF_FILE: Final = re.compile(r"^(?:purchases/)?[a-z]+/doc-\d{3}\.pdf$")
# Un PDF de ejemplo pesa decenas de KiB; esto solo corta un fichero que no lo es.
MAX_PDF_BYTES: Final = 5 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class HistoryDocument:
    """Un PDF del histórico y lo que pone, ya en el dominio.

    Una factura o un documento de un proveedor trae su extracción
    (``extraction``); un «otro», solo su clase (``other``). ``review_reasons``
    son los motivos que calcula el dominio: sin ellos, entra aprobado; con
    ellos, en revisión.
    """

    name: str
    content: bytes
    text_source: TextSource
    extraction: Extraction | None = None
    other: OtherDocumentKind | None = None

    def __post_init__(self) -> None:
        if (self.extraction is None) == (self.other is None):
            msg = "Un documento del histórico trae su extracción o es un «otro»."
            raise DemoDataError(msg)

    @property
    def review_reasons(self) -> frozenset[ReviewReasonCode]:
        if self.extraction is None:
            return frozenset()
        return frozenset(reason.code for reason in review_reasons(self.extraction))

    def __repr__(self) -> str:
        return f"HistoryDocument(name={self.name!r}, bytes={len(self.content)})"


def read_pdf(files_dir: Path, file: str, sha256: str) -> bytes:
    """El PDF ``file`` de ``files_dir``, si es el de los datos de ejemplo."""
    if not _PDF_FILE.fullmatch(file):
        raise shape("documents.file")
    path = files_dir / file
    try:
        if path.stat().st_size > MAX_PDF_BYTES:
            msg = f"samples/{file} es demasiado grande para ser de ejemplo."
            raise DemoDataError(msg)
        content = path.read_bytes()
    except FileNotFoundError:
        msg = f"Falta samples/{file}."
        raise DemoDataError(msg) from None
    if hashlib.sha256(content).hexdigest() != sha256:
        msg = f"samples/{file} no es el de manifest.json."
        raise DemoDataError(msg)
    return content


def history_document(
    truth: Json, *, label: str, name: str, content: bytes, created_at: datetime
) -> HistoryDocument:
    """El documento con lo que pone. ``label`` lo nombra en los errores; ``name`` es su fichero."""
    text_source = TextSource.OCR if truth.get("scanned") is True else TextSource.PDF_TEXT
    if truth.get("document_type") == DocumentKind.OTHER.value:
        return HistoryDocument(
            name=name, content=content, text_source=text_source, other=_other(truth)
        )
    document = HistoryDocument(
        name=name,
        content=content,
        text_source=text_source,
        extraction=extraction_from_truth(
            truth, extraction_id=ExtractionId(uuid4()), created_at=created_at
        ),
    )
    _check_reasons(document, truth, label)
    return document


def _other(truth: Json) -> OtherDocumentKind:
    label = text(mapping(truth.get("other"), "other").get("kind"), "other.kind")
    try:
        return OtherDocumentKind(label)
    except ValueError:
        raise shape("other.kind") from None


def _check_reasons(document: HistoryDocument, truth: Json, name: str) -> None:
    """Los motivos que calcula el dominio son los que espera la verdad de referencia."""
    where = "expected_review_reasons"
    try:
        expected = {ReviewReasonCode(text(code, where)) for code in items(truth.get(where), where)}
    except ValueError:
        raise shape(where) from None
    if document.review_reasons != expected:
        # Solo el documento y los códigos del dominio: nada de lo impreso.
        msg = (
            f"Los motivos de revisión que calcula el dominio para {name} no son los "
            "esperados en su verdad de referencia."
        )
        raise DemoDataError(msg)


def extraction_from_truth(
    truth: Json, *, extraction_id: ExtractionId, created_at: datetime
) -> Extraction:
    """Lo impreso de la verdad de referencia como la extracción del modelo, con confianza alta.

    Es lo que daría un extractor perfecto. Lanza ``DemoDataError`` si un
    campo no tiene la forma esperada, y los errores del dominio si un valor no
    es válido.

    El asunto (``extraction.subject``, ADR-020) es opcional en el JSON: sin la
    clave, la extracción queda «sin leer», como una verdad anterior al asunto;
    con ``null``, «seguro que no está impreso». El texto ya viene normalizado
    y no se toca: si no lo está, lo rechaza el dominio.
    """
    printed = mapping(truth.get("extraction"), "extraction")
    kind = DocumentKind(text(truth.get("document_type"), "document_type"))
    withholding = mapping_or_empty(printed.get("withholding"), "withholding")
    guarantee = mapping_or_empty(printed.get("guarantee"), "guarantee")
    return Extraction(
        id=extraction_id,
        origin=ExtractionOrigin.MODEL,
        created_at=created_at,
        kind=kind,
        issuer=_party(printed.get("issuer"), "issuer"),
        customer=_party(printed.get("customer"), "customer"),
        number=_ok(optional_text(printed.get("number"), "number")),
        issue_date=_ok(day(printed.get("date"), "date")),
        valid_until=_ok(day(printed.get("valid_until"), "valid_until")),
        due_date=_ok(day(printed.get("due_date"), "due_date")),
        subject=_subject(printed),
        lines=tuple(
            _line(line, supplier=kind.is_supplier) for line in items(printed.get("lines"), "lines")
        ),
        vat_breakdown=tuple(
            ExtractedVatRow(
                rate=_ok(percentage(row.get("rate"), "vat_breakdown.rate")),
                base=_ok(money(row.get("base"), "vat_breakdown.base")),
                amount=_ok(money(row.get("amount"), "vat_breakdown.amount")),
            )
            for row in (
                mapping(item, "vat_breakdown")
                for item in items(printed.get("vat_breakdown"), "vat_breakdown")
            )
        ),
        reverse_charge=_ok(flag(printed.get("reverse_charge"), "reverse_charge")),
        withholding_rate=_ok(percentage(withholding.get("rate"), "withholding.rate")),
        withholding_amount=_ok(money(withholding.get("amount"), "withholding.amount")),
        guarantee_rate=_ok(percentage(guarantee.get("rate"), "guarantee.rate")),
        guarantee_amount=_ok(money(guarantee.get("amount"), "guarantee.amount")),
        total=_ok(money(printed.get("total"), "total")),
        amount_due=_ok(money(printed.get("amount_due"), "amount_due")),
    )


def _subject(printed: Json) -> Extracted[str] | None:
    if "subject" not in printed:
        return None
    return _ok(optional_text(printed["subject"], "subject"))


def _ok[T](value: T | None) -> Extracted[T]:
    return Extracted(value, Confidence.HIGH)


def _party(value: object, where: str) -> ExtractedParty:
    party = mapping(value, where)
    return ExtractedParty(
        name=_ok(optional_text(party.get("name"), f"{where}.name")),
        tax_id=_ok(optional_text(party.get("tax_id"), f"{where}.tax_id")),
        address=_ok(optional_text(party.get("address"), f"{where}.address")),
    )


def _line(value: object, *, supplier: bool) -> ExtractedLine:
    line = mapping(value, "lines")
    quantity = decimal(line.get("quantity"), "lines.quantity")
    price = decimal(line.get("unit_price"), "lines.unit_price")
    return ExtractedLine(
        concept=_ok(optional_text(line.get("concept"), "lines.concept")),
        quantity=_ok(None if quantity is None else Quantity(quantity)),
        unit=_ok(optional_text(line.get("unit"), "lines.unit")),
        unit_price=_ok(None if price is None else UnitPrice(price)),
        discount=_ok(percentage(line.get("discount"), "lines.discount")),
        amount=_ok(money(line.get("amount"), "lines.amount")),
        vat_rate=_ok(percentage(line.get("vat_rate"), "lines.vat_rate")),
        # La referencia del artículo solo se extrae en los documentos de un proveedor.
        item_reference=_ok(optional_text(line.get("item_reference"), "lines.item_reference"))
        if supplier
        else None,
    )
