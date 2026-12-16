"""Muestras de precio guionizadas para las pruebas de propuestas y sugerencias (ADR-023)."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from kapataz.application.ports.billing_queries import PriceSample, SourceKind, SourceRef
from kapataz.domain.billing.money import Money


def price_sample(
    description: str,
    amount: str,
    *,
    issued: date,
    unit: str | None = None,
    kind: SourceKind = SourceKind.HISTORICAL_INVOICE,
) -> PriceSample:
    return PriceSample(
        ref=SourceRef(kind=kind, id=uuid4(), number="F-0001", issue_date=issued),
        description=description,
        unit_price=Money(Decimal(amount)),
        quantity=None,
        unit=unit,
    )
