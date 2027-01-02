"""Una cuenta con al menos una fila en cada tabla de negocio, para las pruebas que las recorren."""

import asyncio
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditActor, AuditEvent, AuditEventId, AuditEventType
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.ids import PaymentId, QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import Payment, PaymentMethod
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import PriceSource, Quote, QuoteLine, QuoteStatus, QuoteVersion
from kapataz.domain.catalog.concepts import DismissedSuggestion
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.former_data import FormerDataKind, FormerDatum
from kapataz.domain.purchases.ids import SupplierId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.ai_usage_support import CountingLlm, classification_request, meter
from tests.assistant_support import add_agent_rows
from tests.billing_support import (
    SEED_AT,
    add_corrective_draft,
    add_customer,
    add_draft,
    create_account,
    save_issuer,
)
from tests.demo_support import add_demo_space
from tests.documents_support import add_approved, add_in_review
from tests.integration.conftest import OWNER_ROLE, TestDatabase
from tests.integration.persistence.conftest import issue_use_case, run_sql
from tests.integration.persistence.purchases_support import add_purchase
from tests.search_support import MODEL_A, add_chunk


@dataclass(frozen=True)
class SeededAccount:
    """Una cuenta con al menos una fila en cada tabla de negocio."""

    tenant_id: TenantId
    customer_id: UUID
    quote_id: UUID
    quote_version_id: UUID
    quote_line_id: UUID
    issued_invoice_id: UUID
    draft_invoice_id: UUID
    corrective_invoice_id: UUID
    payment_id: UUID
    invoice_document_id: UUID
    quote_document_id: UUID
    extraction_id: UUID
    historical_invoice_id: UUID
    historical_quote_id: UUID
    chunk_id: UUID
    user_id: UUID
    conversation_id: UUID
    agent_run_id: UUID
    assistant_message_id: UUID
    agent_step_id: UUID
    pending_action_id: UUID


def seed_every_table(
    factory: SqlAlchemyUnitOfWorkFactory, database: TestDatabase, *, demo_of: TenantId | None = None
) -> SeededAccount:
    """Una cuenta nueva o, con ``demo_of``, la demostración de esa cuenta y con su usuario."""
    if demo_of is None:
        tenant_id = asyncio.run(create_account(factory))  # tenants y professional
    else:
        tenant_id = asyncio.run(add_demo_space(factory, demo_of))
        asyncio.run(save_issuer(factory, tenant_id))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    quote_line = QuoteLine(
        id=QuoteLineId(uuid4()),
        description="Alicatado",
        quantity=Quantity(Decimal(12)),
        unit_price=Money.of("24.50"),
        price_source=PriceSource.manual(),
    )
    version = QuoteVersion(
        id=QuoteVersionId(uuid4()),
        version=1,
        lines=(quote_line,),
        recipient_type=RecipientType.PRIVATE,
        dwelling_over_two_years=True,
        valid_until=None,
        created_at=SEED_AT,
    )
    quote = Quote(
        id=QuoteId(uuid4()),
        tenant_id=tenant_id,
        customer_id=customer_id,
        number=DocumentNumber(Series.quotes(), 2026, 1),
        status=QuoteStatus.DRAFT,
        versions=(version,),
        created_at=SEED_AT,
    )
    item = CatalogItem(
        id=CatalogItemId(uuid4()),
        tenant_id=tenant_id,
        concept="Punto de luz",
        unit="ud",
        reference_price=Money.of("45.90"),
        origin=CatalogItemOrigin.MANUAL,
        is_material=False,
        created_at=SEED_AT,
    )
    issued_draft = asyncio.run(add_draft(factory, tenant_id, customer_id))
    # invoices, invoice_lines, series_counters, billing_chain_heads y billing_records.
    issued = asyncio.run(issue_use_case(factory).execute(tenant_id, issued_draft)).invoice
    draft_id = asyncio.run(add_draft(factory, tenant_id, customer_id))
    corrective_id = asyncio.run(add_corrective_draft(factory, tenant_id, customer_id, issued))
    payment = Payment(
        id=PaymentId(uuid4()),
        tenant_id=tenant_id,
        invoice_id=issued.id,
        amount=Money.of("100.00"),
        paid_at=date(2026, 11, 20),
        method=PaymentMethod.TRANSFER,
        created_at=SEED_AT,
    )
    voided = replace(payment, id=PaymentId(uuid4()))

    async def add_rest() -> None:
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.quotes.add(quote)
            await uow.catalog.add(item)
            await uow.catalog.dismiss_suggestion(
                tenant_id, DismissedSuggestion.of("Alicatado", "m2"), at=SEED_AT
            )
            await uow.payments.add(payment)
            await uow.payments.add(voided)
            await uow.commit()

    asyncio.run(add_rest())
    # source_documents, extractions, extraction_fields, los dos históricos, sus
    # filas de IVA y sus líneas (las de factura y las de presupuesto).
    invoice_document, historical_invoice = asyncio.run(
        add_approved(factory, tenant_id, customer_id, DocumentKind.INVOICE)
    )
    quote_document, historical_quote = asyncio.run(
        add_approved(factory, tenant_id, customer_id, DocumentKind.QUOTE)
    )
    assert invoice_document.extraction is not None
    # ai_usage: una petición de la ingesta del documento, por el decorador real.
    metered = meter(factory).bind(CountingLlm(), tenant_id, document_id=invoice_document.id)
    asyncio.run(metered.generate(classification_request()))
    # chunks y chunk_embeddings: un fragmento de cada histórico, uno con su vector.
    chunk_id = add_chunk(
        database, historical_invoice, "Reforma del baño", embeddings={MODEL_A: [1.0, 0.0, 0.0]}
    )
    add_chunk(database, historical_quote, "Alicatado de la cocina")
    # conversations, conversation_messages, agent_runs, agent_steps y pending_actions.
    agent = add_agent_rows(database, tenant_id, user_of=demo_of)
    # audit_events: el alta del presupuesto, hecha por el usuario de la conversación.
    asyncio.run(add_audit_event(factory, tenant_id, agent.user_id, quote.id))
    # payment_voids: la anulación del segundo cobro.
    run_sql(
        database,
        OWNER_ROLE,
        "INSERT INTO payment_voids (payment_id, tenant_id, user_id, voided_at) "
        "VALUES (:payment, :tenant, :user, now())",
        {"payment": voided.id, "tenant": tenant_id, "user": agent.user_id},
    )
    # transcriptions: un dictado terminado del mismo usuario.
    run_sql(
        database,
        OWNER_ROLE,
        "INSERT INTO transcriptions (id, tenant_id, user_id, status, duration_ms, text, "
        "created_at, finished_at) VALUES (gen_random_uuid(), :tenant, :user, 'done', 3000, "
        "'Alicatado del baño', now(), now())",
        {"tenant": tenant_id, "user": agent.user_id},
    )
    # suppliers y las tres tablas de la compra: una factura de proveedor.
    purchase_document = asyncio.run(
        add_in_review(factory, tenant_id, DocumentKind.SUPPLIER_INVOICE)
    )
    purchase = add_purchase(database, tenant_id, purchase_document.id)
    # former_party_data: uno del cliente, otro del proveedor y otro del profesional.
    asyncio.run(_add_former_data(factory, tenant_id, customer_id, purchase.supplier_id))
    return SeededAccount(
        tenant_id=tenant_id,
        customer_id=customer_id,
        quote_id=quote.id,
        quote_version_id=version.id,
        quote_line_id=quote_line.id,
        issued_invoice_id=issued.id,
        draft_invoice_id=draft_id,
        corrective_invoice_id=corrective_id,
        payment_id=payment.id,
        invoice_document_id=invoice_document.id,
        quote_document_id=quote_document.id,
        extraction_id=invoice_document.extraction.id,
        historical_invoice_id=historical_invoice.id,
        historical_quote_id=historical_quote.id,
        chunk_id=chunk_id,
        user_id=agent.user_id,
        conversation_id=agent.conversation_id,
        agent_run_id=agent.agent_run_id,
        assistant_message_id=agent.assistant_message_id,
        agent_step_id=agent.agent_step_id,
        pending_action_id=agent.pending_action_id,
    )


async def _add_former_data(
    factory: SqlAlchemyUnitOfWorkFactory, tenant_id: TenantId, customer_id: UUID, supplier_id: UUID
) -> None:
    former = (FormerDatum(FormerDataKind.NAME, "Nombre Anterior"),)
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.customers.former.remember(CustomerId(customer_id), former)
        await uow.suppliers.former.remember(SupplierId(supplier_id), former)
        await uow.professional.former.remember(tenant_id, former)
        await uow.commit()


async def add_audit_event(
    factory: UnitOfWorkFactory, tenant_id: TenantId, user_id: UUID, quote_id: UUID
) -> None:
    event = AuditEvent.record(
        id=AuditEventId(uuid4()),
        tenant_id=tenant_id,
        actor=AuditActor.USER,
        user_id=UserId(user_id),
        event_type=AuditEventType.QUOTE_CREATED,
        subject_id=quote_id,
        clock=FrozenClock(SEED_AT),
    )
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.audit_events.add(event)
        await uow.commit()
