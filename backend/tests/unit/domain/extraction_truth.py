"""Convierte la verdad de referencia del Bloque 3 (``evals/extraction``) en ``Extraction``.

Los JSON son dato de prueba no confiable (ADR-020, ``evals/README.md``): aquí
solo se leen sus campos de importes, fechas y textos para construir objetos del
dominio; ningún texto se interpreta. Cada campo va con confianza alta, que es lo
que daría un extractor perfecto: así la prueba mide solo la validación.
"""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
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

REPO_ROOT = Path(__file__).resolve().parents[4]
TRUTH_DIR = REPO_ROOT / "evals" / "extraction"
_CREATED_AT = datetime(2026, 11, 23, tzinfo=UTC)


def truth_files() -> list[Path]:
    return sorted(TRUTH_DIR.glob("*/doc-*.json"))


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def to_extraction(truth: dict[str, Any]) -> Extraction:
    printed = truth["extraction"]
    withholding = printed["withholding"] or {}
    guarantee = printed["guarantee"] or {}
    return Extraction(
        id=ExtractionId(uuid4()),
        origin=ExtractionOrigin.MODEL,
        created_at=_CREATED_AT,
        kind=DocumentKind(truth["document_type"]),
        issuer=_party(printed["issuer"]),
        customer=_party(printed["customer"]),
        number=_ok(printed["number"]),
        issue_date=_ok(_date(printed["date"])),
        valid_until=_ok(_date(printed["valid_until"])),
        due_date=_ok(_date(printed["due_date"])),
        lines=tuple(_line(line) for line in printed["lines"]),
        vat_breakdown=tuple(
            ExtractedVatRow(
                rate=_ok(_pct(row["rate"])),
                base=_ok(_money(row["base"])),
                amount=_ok(_money(row["amount"])),
            )
            for row in printed["vat_breakdown"]
        ),
        reverse_charge=_ok(bool(printed["reverse_charge"])),
        withholding_rate=_ok(_pct(withholding.get("rate"))),
        withholding_amount=_ok(_money(withholding.get("amount"))),
        guarantee_rate=_ok(_pct(guarantee.get("rate"))),
        guarantee_amount=_ok(_money(guarantee.get("amount"))),
        total=_ok(_money(printed["total"])),
        amount_due=_ok(_money(printed["amount_due"])),
    )


def _ok[T](value: T | None) -> Extracted[T]:
    return Extracted(value, Confidence.HIGH)


def _party(data: dict[str, Any]) -> ExtractedParty:
    return ExtractedParty(
        name=_ok(data["name"]), tax_id=_ok(data["tax_id"]), address=_ok(data["address"])
    )


def _line(data: dict[str, Any]) -> ExtractedLine:
    return ExtractedLine(
        concept=_ok(data["concept"]),
        quantity=_ok(Quantity(Decimal(data["quantity"]))),
        unit=_ok(data["unit"]),
        unit_price=_ok(_money(data["unit_price"])),
        discount=_ok(_pct(data["discount"])),
        amount=_ok(_money(data["amount"])),
        vat_rate=_ok(_pct(data["vat_rate"])),
    )


def _money(text: str | None) -> Money | None:
    return None if text is None else Money(Decimal(text))


def _pct(text: str | None) -> Percentage | None:
    return None if text is None else Percentage(Decimal(text))


def _date(text: str | None) -> date | None:
    return None if text is None else date.fromisoformat(text)
