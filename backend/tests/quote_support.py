"""Presupuestos de prueba para los repositorios y los casos de uso (Bloque 7).

Datos sintéticos (ADR-020). Sirven con el doble en memoria y con PostgreSQL.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import PriceSource, Quote, QuoteLine, QuoteStatus, QuoteVersion
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.infrastructure.clock import FrozenClock
from tests.billing_support import SEED_AT
from tests.unit.domain.billing_factories import SENT_PARTIES


def quote_line(price: str | None = "24.50", **changes: Any) -> QuoteLine:
    """Una línea a mano (o sin precio, con ``None``)."""
    values: dict[str, Any] = {
        "id": QuoteLineId(uuid4()),
        "description": "Alicatado",
        "quantity": Quantity(Decimal(12)),
        "unit_price": None if price is None else Money.of(price),
        "price_source": PriceSource.none() if price is None else PriceSource.manual(),
        "unit": "m2",
    }
    values.update(changes)
    return QuoteLine(**values)


def draft_version(number: int = 1, *lines: QuoteLine, **changes: Any) -> QuoteVersion:
    """Versión sin enviar, completa para enviarse si sus líneas tienen precio."""
    values: dict[str, Any] = {
        "id": QuoteVersionId(uuid4()),
        "version": number,
        "lines": lines or (quote_line(),),
        "recipient_type": RecipientType.PRIVATE,
        "dwelling_over_two_years": True,
        "valid_until": None,
        "created_at": SEED_AT,
    }
    values.update(changes)
    return QuoteVersion(**values)


def draft_quote(
    tenant_id: TenantId,
    customer_id: CustomerId,
    *,
    sequence: int = 1,
    created_at: datetime = SEED_AT,
    version: QuoteVersion | None = None,
) -> Quote:
    return Quote(
        id=QuoteId(uuid4()),
        tenant_id=tenant_id,
        customer_id=customer_id,
        number=DocumentNumber(Series.quotes(), created_at.year, sequence),
        status=QuoteStatus.DRAFT,
        versions=(version or draft_version(created_at=created_at),),
        created_at=created_at,
    )


async def add_quote(
    factory: UnitOfWorkFactory,
    tenant_id: TenantId,
    customer_id: CustomerId,
    *,
    sequence: int = 1,
    created_at: datetime = SEED_AT,
    sent_at: datetime | None = None,
    version: QuoteVersion | None = None,
) -> Quote:
    """Guarda un borrador o, con ``sent_at``, uno enviado ese momento."""
    quote = draft_quote(
        tenant_id, customer_id, sequence=sequence, created_at=created_at, version=version
    )
    if sent_at is not None:
        quote = quote.send(clock=FrozenClock(sent_at), parties=SENT_PARTIES)
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.quotes.add(quote)
        await uow.commit()
    return quote


async def add_named_customer(
    factory: UnitOfWorkFactory, tenant_id: TenantId, name: str
) -> CustomerId:
    customer_id = CustomerId(uuid4())
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.customers.add(
            Customer(
                id=customer_id,
                tenant_id=tenant_id,
                name=name,
                tax_id=None,
                address=None,
                created_at=SEED_AT,
            )
        )
        await uow.commit()
    return customer_id
