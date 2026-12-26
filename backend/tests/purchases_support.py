"""Proveedores y compras confirmadas, en memoria o en PostgreSQL, para las pruebas de compras."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import TextSource
from kapataz.domain.purchases.confirmation import purchase_from
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from tests.billing_support import SEED_AT
from tests.documents_api_support import model_supplier_extraction
from tests.documents_support import add_document, new_document
from tests.unit.domain.document_factories import PROFESSIONAL, ext_line, money, ok, vat_row


def in_tenant(factory, tenant_id, action):
    async def run():
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            result = await action(uow)
            await uow.commit()
            return result

    return asyncio.run(run())


def add_supplier(factory, tenant_id, name="Suministros Pérez", tax_id=None):
    supplier = Supplier(
        id=SupplierId(uuid4()),
        tenant_id=tenant_id,
        name=name,
        tax_id=None if tax_id is None else SupplierTaxId(tax_id),
        address=None,
        created_at=SEED_AT,
    )
    in_tenant(factory, tenant_id, lambda uow: uow.suppliers.add(supplier))
    return supplier


def reviewed(factory, tenant_id, *, minutes=0, kind=DocumentKind.SUPPLIER_INVOICE, **changes):
    document = replace(new_document(tenant_id), uploaded_at=SEED_AT + timedelta(minutes=minutes))
    asyncio.run(add_document(factory, document))
    ready = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        model_supplier_extraction(kind, **changes), professional_tax_id=PROFESSIONAL
    )
    in_tenant(factory, tenant_id, lambda uow: uow.documents.save(ready))
    return ready


def buy(factory, supplier, number, day, **changes):
    tenant_id = supplier.tenant_id
    changes = {"number": ok(number), "issue_date": ok(day), **changes}
    approved, extraction = reviewed(factory, tenant_id, **changes).confirm(at=SEED_AT)
    purchase = purchase_from(
        extraction,
        purchase_id=PurchaseDocumentId(uuid4()),
        tenant_id=tenant_id,
        source_document_id=approved.id,
        supplier_id=supplier.id,
        approved_at=SEED_AT,
    )

    async def save(uow):
        await uow.documents.save(approved)
        await uow.purchases.add(purchase)

    in_tenant(factory, tenant_id, save)
    return purchase


def priced_line(concept, unit_price, *, quantity="10", unit="m", discount=None, reference=None):
    """Las líneas de una factura de 1000,00 € de base con ``concept`` a ese precio.

    La segunda línea completa la base: el resto de la factura no cambia y cuadra.
    """
    net = Decimal(quantity) * Decimal(unit_price) * (100 - Decimal(discount or 0)) / 100
    amount = net.quantize(Decimal("0.01"), ROUND_HALF_UP)
    rest = str(1000 - amount)
    return (
        ext_line(
            concept,
            quantity,
            unit_price,
            str(amount),
            unit=unit,
            discount=discount,
            reference=None if reference is None else ok(reference),
        ),
        ext_line("Resto del pedido", "1", rest, rest),
    )


CREDIT_NOTE = {
    "lines": (
        ext_line("Devolución", "1", "-50.00", "-50.00"),
        ext_line("Devolución de libros", "1", "-50.00", "-50.00", rate="10"),
    ),
    "vat_breakdown": (vat_row("21", "-50.00", "-10.50"), vat_row("10", "-50.00", "-5.00")),
    "total": ok(money("-115.50")),
    "amount_due": ok(money("-115.50")),
}
