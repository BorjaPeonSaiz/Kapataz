"""Documentos importados, extracciones e histórico de partida para las pruebas de la ingesta.

Usan la unidad de trabajo que se les pase (real o en memoria) y la extracción
del escenario «Extracción que no cuadra», cuadrando, de
``tests/unit/domain/document_factories.py``.
"""

from dataclasses import replace
from uuid import uuid4

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.extraction import DocumentKind, Extraction
from kapataz.domain.documents.historical import HistoricalInvoice, HistoricalQuote
from kapataz.domain.documents.ids import ExtractionId, SourceDocumentId
from kapataz.domain.documents.source_document import SourceDocument, TextSource
from tests.billing_support import SEED_AT
from tests.unit.domain.document_factories import (
    PROFESSIONAL,
    extraction,
    ok,
    supplier_extraction,
)

type Historical = HistoricalInvoice | HistoricalQuote


def new_document(
    tenant_id: TenantId, *, content: bytes | None = None, filename: str = "Factura.pdf"
) -> SourceDocument:
    """Documento recién subido; sin ``content``, con un hash único."""
    data = content if content is not None else f"%PDF-1.7 {uuid4()}".encode()
    return SourceDocument.upload(
        id=SourceDocumentId(uuid4()),
        tenant_id=tenant_id,
        filename=filename,
        content_hash=ContentHash.of(data),
        at=SEED_AT,
    )


def fresh_extraction(kind: DocumentKind = DocumentKind.INVOICE) -> Extraction:
    return replace(extraction(kind=kind), id=ExtractionId(uuid4()))


def fresh_supplier_extraction(kind: DocumentKind = DocumentKind.SUPPLIER_INVOICE) -> Extraction:
    return replace(supplier_extraction(kind), id=ExtractionId(uuid4()))


async def add_document(factory, document: SourceDocument) -> SourceDocument:
    async with factory() as uow:
        await uow.set_tenant(document.tenant_id)
        await uow.documents.add(document)
        await uow.commit()
    return document


async def add_in_review(
    factory, tenant_id: TenantId, kind: DocumentKind = DocumentKind.INVOICE
) -> SourceDocument:
    """Documento leído con la extracción del modelo: listo para aprobar."""
    document = await add_document(factory, new_document(tenant_id))
    extracted = fresh_supplier_extraction(kind) if kind.is_supplier else fresh_extraction(kind)
    reviewed = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        extracted, professional_tax_id=PROFESSIONAL
    )
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.documents.save(reviewed)
        await uow.commit()
    return reviewed


async def add_approved(
    factory,
    tenant_id: TenantId,
    customer_id: CustomerId,
    kind: DocumentKind = DocumentKind.INVOICE,
) -> tuple[SourceDocument, Historical]:
    """Documento aprobado con su histórico, en una transacción como la aprobación (RF-IN-06)."""
    reviewed = await add_in_review(factory, tenant_id, kind)
    approved, historical = reviewed.approve(
        historical_id=uuid4(), customer_id=customer_id, at=SEED_AT
    )
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.documents.save(approved)
        await uow.historical.add(historical)
        await uow.commit()
    return approved, historical


async def approve_numbered(
    factory, tenant_id: TenantId, customer_id: CustomerId, number: str
) -> tuple[SourceDocument, Historical]:
    """Factura histórica aprobada con el número impreso ``number`` (RN-F-08)."""
    extracted = replace(fresh_extraction(DocumentKind.INVOICE), number=ok(number))
    document = await add_document(factory, new_document(tenant_id))
    ready = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        extracted, professional_tax_id=PROFESSIONAL
    )
    approved, historical = ready.approve(historical_id=uuid4(), customer_id=customer_id, at=SEED_AT)
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.documents.save(approved)
        await uow.historical.add(historical)
        await uow.commit()
    return approved, historical
