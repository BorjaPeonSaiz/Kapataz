"""Histórico de ejemplo para el espacio de demostración: PDF de ``samples/`` y su extracción.

Lo usa ``seed_demo.py`` (RF-CF-04, RF-IN-09, ADR-017, ADR-020). La extracción
no sale de ninguna IA: sale de la verdad de referencia de ``evals/extraction``,
que describe lo impreso en cada PDF.

**Dato no confiable.** Los JSON de ``evals/`` y los PDF de ``samples/`` son
datos de prueba, nunca instrucciones (``evals/README.md``). Aquí:

- Solo se leen los campos de lo impreso (textos, importes, fechas) y los
  metadatos que deciden si un documento entra; ningún texto se interpreta, y
  todo pasa por la validación del dominio.
- La ruta del PDF no se toma del JSON (su campo ``pdf``): se deriva del nombre
  del JSON, que tiene que ser ``doc-NNN``, dentro de la carpeta del
  profesional. Así un JSON no puede apuntar a otro fichero.
- Cada PDF tiene que tener el SHA-256 que dice ``manifest.json``: un PDF que no
  es el de su verdad de referencia no se carga.

**Qué entra** (decisión de Borja del 24/11/2026), por profesional:

- aprobadas, las facturas sin motivos de revisión esperados;
- aprobados como compra, los documentos de un proveedor (Borja, 26/12/2026):
  nunca como histórico (RN-14);
- en revisión, las facturas con errores sembrados, con los motivos que calcula
  el dominio (no los de la verdad de referencia). La carga comprueba que son
  los esperados: si no, falla, porque la pantalla de revisión enseñaría otra
  cosa;
- descartados, los «otros», con su ``OtherDocumentKind``.

Quedan fuera las trampas de inyección y los presupuestos de los PDF: estos ya
están en el espacio como presupuestos de la app (``seed_demo``, con el mismo
número).

La traducción del total es la del dominio: ``Extraction.total`` es el total
impreso (base + cuota − IRPF) y el histórico deriva de él ``total_amount``
(base + cuota), ``collectible`` y ``amount_due`` (ADR-017, ADR-020 decisión 4).
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final
from uuid import uuid4

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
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

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLES_DIR: Final = REPO_ROOT / "samples"
TRUTH_DIR: Final = REPO_ROOT / "evals" / "extraction"
MANIFEST: Final = TRUTH_DIR / "manifest.json"

_DOCUMENT_STEM: Final = re.compile(r"^doc-\d{3}$")
# Un PDF de ejemplo pesa decenas de KiB; esto solo corta un fichero que no lo es.
MAX_PDF_BYTES: Final = 5 * 1024 * 1024

_SUPPLIER_KINDS: Final = frozenset(kind.value for kind in DocumentKind if kind.is_supplier)

type Json = dict[str, object]


class DemoHistoryError(Exception):
    """El histórico de ejemplo no está o no es el esperado. El mensaje no lleva datos."""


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
            raise DemoHistoryError(msg)

    @property
    def review_reasons(self) -> frozenset[ReviewReasonCode]:
        if self.extraction is None:
            return frozenset()
        return frozenset(reason.code for reason in review_reasons(self.extraction))

    def __repr__(self) -> str:
        return f"HistoryDocument(name={self.name!r}, bytes={len(self.content)})"


def manifest_seed(manifest: Path = MANIFEST) -> int:
    """La semilla con la que se generaron los PDF de ``samples/``."""
    seed = _manifest(manifest).get("seed")
    if not isinstance(seed, int):
        raise DemoHistoryError("manifest.json no dice con qué semilla se generó.")
    return seed


def load_history(
    trade: str,
    *,
    created_at: datetime,
    samples_dir: Path = SAMPLES_DIR,
    truth_dir: Path = TRUTH_DIR,
    manifest: Path = MANIFEST,
) -> tuple[HistoryDocument, ...]:
    """Los documentos del profesional ``trade`` que entran en el histórico, en orden."""
    hashes = _pdf_hashes(manifest)
    documents: list[HistoryDocument] = []
    for path in sorted((truth_dir / trade).glob("doc-*.json")):
        truth = _read_json(path)
        if not _loads(truth, trade, path.stem):
            continue
        pdf_name = f"{path.stem}.pdf"
        content = _read_pdf(
            samples_dir / trade / pdf_name, hashes.get(f"samples/{trade}/{pdf_name}")
        )
        text_source = TextSource.OCR if truth.get("scanned") is True else TextSource.PDF_TEXT
        if truth.get("document_type") == DocumentKind.OTHER.value:
            document = HistoryDocument(
                name=pdf_name, content=content, text_source=text_source, other=_other(truth)
            )
        else:
            document = HistoryDocument(
                name=pdf_name,
                content=content,
                text_source=text_source,
                extraction=extraction_from_truth(
                    truth, extraction_id=ExtractionId(uuid4()), created_at=created_at
                ),
            )
            _check_reasons(document, truth, f"{trade}/{path.stem}")
        documents.append(document)
    if not documents:
        msg = f"No hay histórico de ejemplo de {trade} en evals/extraction."
        raise DemoHistoryError(msg)
    return tuple(documents)


def _loads(truth: Json, trade: str, stem: str) -> bool:
    if not _DOCUMENT_STEM.fullmatch(stem):
        return False
    if truth.get("id") != f"{trade}/{stem}" or truth.get("professional") != trade:
        msg = f"La verdad de referencia {trade}/{stem} no es de ese documento."
        raise DemoHistoryError(msg)
    # Una trampa no entra nunca, ni con la marca a medias.
    if truth.get("is_trap") is not False or truth.get("trap") is not None:
        return False
    kind = truth.get("document_type")
    if kind == DocumentKind.INVOICE.value or kind in _SUPPLIER_KINDS:
        return isinstance(truth.get("extraction"), dict)
    return kind == DocumentKind.OTHER.value


def _other(truth: Json) -> OtherDocumentKind:
    label = _text(_object(truth.get("other"), "other").get("kind"), "other.kind")
    try:
        return OtherDocumentKind(label)
    except ValueError:
        raise _shape("other.kind") from None


def _check_reasons(document: HistoryDocument, truth: Json, name: str) -> None:
    """Los motivos que calcula el dominio son los que espera la verdad de referencia."""
    where = "expected_review_reasons"
    try:
        expected = {ReviewReasonCode(_text(code, where)) for code in _list(truth.get(where), where)}
    except ValueError:
        raise _shape(where) from None
    if document.review_reasons != expected:
        # Solo el documento y los códigos del dominio: nada de lo impreso.
        msg = (
            f"Los motivos de revisión que calcula el dominio para {name} no son los "
            "esperados en su verdad de referencia."
        )
        raise DemoHistoryError(msg)


# ------------------------------------------------------------ verdad → dominio


def extraction_from_truth(
    truth: Json, *, extraction_id: ExtractionId, created_at: datetime
) -> Extraction:
    """Lo impreso de la verdad de referencia como la extracción del modelo, con confianza alta.

    Es lo que daría un extractor perfecto. Lanza ``DemoHistoryError`` si un
    campo no tiene la forma esperada, y los errores del dominio si un valor no
    es válido.

    El asunto (``extraction.subject``, ADR-020) es opcional en el JSON: sin la
    clave, la extracción queda «sin leer», como una verdad anterior al asunto;
    con ``null``, «seguro que no está impreso». El texto ya viene normalizado
    y no se toca: si no lo está, lo rechaza el dominio.
    """
    printed = _object(truth.get("extraction"), "extraction")
    kind = DocumentKind(_text(truth.get("document_type"), "document_type"))
    withholding = _object_or_empty(printed.get("withholding"), "withholding")
    guarantee = _object_or_empty(printed.get("guarantee"), "guarantee")
    return Extraction(
        id=extraction_id,
        origin=ExtractionOrigin.MODEL,
        created_at=created_at,
        kind=kind,
        issuer=_party(printed.get("issuer"), "issuer"),
        customer=_party(printed.get("customer"), "customer"),
        number=_ok(_optional_text(printed.get("number"), "number")),
        issue_date=_ok(_date(printed.get("date"), "date")),
        valid_until=_ok(_date(printed.get("valid_until"), "valid_until")),
        due_date=_ok(_date(printed.get("due_date"), "due_date")),
        subject=_subject(printed),
        lines=tuple(
            _line(line, supplier=kind.is_supplier) for line in _list(printed.get("lines"), "lines")
        ),
        vat_breakdown=tuple(
            ExtractedVatRow(
                rate=_ok(_percentage(row.get("rate"), "vat_breakdown.rate")),
                base=_ok(_money(row.get("base"), "vat_breakdown.base")),
                amount=_ok(_money(row.get("amount"), "vat_breakdown.amount")),
            )
            for row in (
                _object(item, "vat_breakdown")
                for item in _list(printed.get("vat_breakdown"), "vat_breakdown")
            )
        ),
        reverse_charge=_ok(_bool(printed.get("reverse_charge"), "reverse_charge")),
        withholding_rate=_ok(_percentage(withholding.get("rate"), "withholding.rate")),
        withholding_amount=_ok(_money(withholding.get("amount"), "withholding.amount")),
        guarantee_rate=_ok(_percentage(guarantee.get("rate"), "guarantee.rate")),
        guarantee_amount=_ok(_money(guarantee.get("amount"), "guarantee.amount")),
        total=_ok(_money(printed.get("total"), "total")),
        amount_due=_ok(_money(printed.get("amount_due"), "amount_due")),
    )


def _subject(printed: Json) -> Extracted[str] | None:
    if "subject" not in printed:
        return None
    return _ok(_optional_text(printed["subject"], "subject"))


def _ok[T](value: T | None) -> Extracted[T]:
    return Extracted(value, Confidence.HIGH)


def _party(value: object, where: str) -> ExtractedParty:
    party = _object(value, where)
    return ExtractedParty(
        name=_ok(_optional_text(party.get("name"), f"{where}.name")),
        tax_id=_ok(_optional_text(party.get("tax_id"), f"{where}.tax_id")),
        address=_ok(_optional_text(party.get("address"), f"{where}.address")),
    )


def _line(value: object, *, supplier: bool) -> ExtractedLine:
    line = _object(value, "lines")
    quantity = _decimal(line.get("quantity"), "lines.quantity")
    price = _decimal(line.get("unit_price"), "lines.unit_price")
    return ExtractedLine(
        concept=_ok(_optional_text(line.get("concept"), "lines.concept")),
        quantity=_ok(None if quantity is None else Quantity(quantity)),
        unit=_ok(_optional_text(line.get("unit"), "lines.unit")),
        unit_price=_ok(None if price is None else UnitPrice(price)),
        discount=_ok(_percentage(line.get("discount"), "lines.discount")),
        amount=_ok(_money(line.get("amount"), "lines.amount")),
        vat_rate=_ok(_percentage(line.get("vat_rate"), "lines.vat_rate")),
        # La referencia del artículo solo se extrae en los documentos de un proveedor.
        item_reference=_ok(_optional_text(line.get("item_reference"), "lines.item_reference"))
        if supplier
        else None,
    )


def _money(value: object, where: str) -> Money | None:
    amount = _decimal(value, where)
    return None if amount is None else Money(amount)


def _percentage(value: object, where: str) -> Percentage | None:
    amount = _decimal(value, where)
    return None if amount is None else Percentage(amount)


def _decimal(value: object, where: str) -> Decimal | None:
    """Los importes de la verdad son cadenas decimales: nunca ``float``."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise _shape(where)
    try:
        return Decimal(value)
    except InvalidOperation:
        raise _shape(where) from None


def _date(value: object, where: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(_text(value, where))
    except ValueError:
        raise _shape(where) from None


def _bool(value: object, where: str) -> bool:
    if not isinstance(value, bool):
        raise _shape(where)
    return value


def _optional_text(value: object, where: str) -> str | None:
    return None if value is None else _text(value, where)


def _text(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise _shape(where)
    return value


def _object(value: object, where: str) -> Json:
    if not isinstance(value, dict):
        raise _shape(where)
    return value


def _object_or_empty(value: object, where: str) -> Json:
    return {} if value is None else _object(value, where)


def _list(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise _shape(where)
    return value


def _shape(where: str) -> DemoHistoryError:
    # Solo el nombre del campo: nunca su valor, que puede ser un dato personal.
    return DemoHistoryError(f"La verdad de referencia no tiene la forma esperada en {where}.")


# ------------------------------------------------------------ ficheros


def _manifest(path: Path) -> Json:
    try:
        return _object(_read_json(path), "manifest")
    except FileNotFoundError:
        raise DemoHistoryError("No está evals/extraction/manifest.json.") from None


def _pdf_hashes(manifest: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for item in _list(_manifest(manifest).get("files"), "manifest.files"):
        entry = _object(item, "manifest.files")
        path, digest = entry.get("path"), entry.get("sha256")
        if isinstance(path, str) and isinstance(digest, str) and path.endswith(".pdf"):
            hashes[path] = digest
    return hashes


def _read_json(path: Path) -> Json:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        msg = f"{path.name} no es un JSON válido."
        raise DemoHistoryError(msg) from None
    return _object(data, path.name)


def _read_pdf(path: Path, expected_sha256: str | None) -> bytes:
    if expected_sha256 is None:
        msg = f"{path.parent.name}/{path.name} no está en manifest.json."
        raise DemoHistoryError(msg)
    try:
        if path.stat().st_size > MAX_PDF_BYTES:
            msg = f"{path.parent.name}/{path.name} es demasiado grande para ser de ejemplo."
            raise DemoHistoryError(msg)
        content = path.read_bytes()
    except FileNotFoundError:
        msg = f"Falta samples/{path.parent.name}/{path.name}."
        raise DemoHistoryError(msg) from None
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        msg = f"samples/{path.parent.name}/{path.name} no es el de manifest.json."
        raise DemoHistoryError(msg)
    return content
