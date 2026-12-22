"""Indexado de las facturas emitidas con la app (ADR-007, «Bloque 8»; RF-CO-04).

Con la unidad de trabajo en memoria y ``FakeEmbeddings``; contra PostgreSQL,
en ``tests/integration/search/test_facturas_de_la_app.py``.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from kapataz.application.ports.search import ChunkKind
from kapataz.application.search.chunking import chunk_invoice
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.customers.update_customer import UpdateCustomer
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.application.use_cases.search.index_invoice import IndexInvoice
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import BillingPhase, CorrectionType, LineOrigin
from kapataz.domain.billing.ids import InvoiceId, QuoteVersionId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import (
    RECIPIENT_TAX_ID,
    SEED_AT,
    DirectIssue,
    add_corrective_draft,
    add_customer,
    corrective_of,
    create_account,
    draft_invoice,
    synthetic_dni,
)
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.unit.domain.billing_factories import (
    CUSTOMER,
    TENANT,
    draft,
    issue,
    line,
    money,
)

pytestmark = pytest.mark.req("RF-CO-04")

ISSUED_AT = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
CLIENT = Customer(
    id=CUSTOMER, tenant_id=TENANT, name="Ana Gil", tax_id=None, address=None, created_at=SEED_AT
)


def _deduction(amount: str) -> LineItem:
    return LineItem(
        description="Anticipo F-2026-0001",
        quantity=Quantity.one(),
        unit_price=money(f"-{amount}"),
        origin=LineOrigin.PRIOR_INVOICE,
        prior_invoice_id=InvoiceId(uuid4()),
    )


# --- Troceado -----------------------------------------------------------------


def test_una_completa_da_el_fragmento_del_documento_y_uno_por_linea():
    invoice = issue(
        draft(
            line("1000.00", description="Alicatado de paredes"),
            line("250.00", description="Plato de ducha", is_material=True),
        )
    )

    chunks = chunk_invoice(invoice, CLIENT)

    assert [(c.kind, c.line_position) for c in chunks] == [
        (ChunkKind.DOCUMENT, None),
        (ChunkKind.LINE, 0),
        (ChunkKind.LINE, 1),
    ]
    assert chunks[0].text == (
        "Factura. Asunto: Reforma de baño. Cliente: Ana Gil. "
        "Conceptos: Alicatado de paredes; Plato de ducha."
    )
    assert chunks[1].text == "Reforma de baño. Alicatado de paredes"
    assert {c.invoice_id for c in chunks} == {invoice.id}
    assert {c.document_kind for c in chunks} == {DocumentKind.INVOICE}
    assert {c.issue_date for c in chunks} == {invoice.issue_date}
    assert [c.amount for c in chunks] == [money("1250.00"), money("1000.00"), money("250.00")]


def test_de_una_final_solo_los_trabajos_sin_lo_que_resta_las_fases_anteriores():
    work = line("3000.00", description="Instalación eléctrica", origin=LineOrigin.QUOTE)
    extra = line("500.00", description="Punto de luz en terraza", origin=LineOrigin.ADDITIONAL)
    final = issue(
        draft(
            work,
            _deduction("1000.00"),
            extra,
            phase_type=BillingPhase.FINAL,
            quote_version_id=QuoteVersionId(uuid4()),
        )
    )

    chunks = chunk_invoice(final, CLIENT)

    # Las posiciones son las de la factura: la línea 1 es la que resta.
    assert [c.line_position for c in chunks] == [None, 0, 2]
    assert "Anticipo" not in " ".join(c.text for c in chunks)
    # Lo que vale la obra, no lo que queda por cobrar.
    assert chunks[0].amount == money("3500.00")
    assert final.totals.base == money("2500.00")


def test_sin_nif_del_cliente_ni_del_destinatario_copiado():
    client = replace(CLIENT, tax_id=RECIPIENT_TAX_ID)
    invoice = issue(draft(line("100.00", description="Revisión del cuadro, NIF B12345674")))

    texts = " ".join(c.text for c in chunk_invoice(invoice, client))

    assert "B12345674" not in texts
    assert "Revisión del cuadro" in texts


def test_un_borrador_no_se_trocea():
    with pytest.raises(ValueError, match="emitida"):
        chunk_invoice(draft(line("100.00")), CLIENT)


# --- Emisión, indexado y reindexado -------------------------------------------


class Scene:
    """Una cuenta con un cliente y lo necesario para emitir e indexar."""

    def __init__(self) -> None:
        self.factory = factory = MemoryUnitOfWorkFactory()
        self.tenant_id: TenantId = asyncio.run(create_account(factory))
        self.customer_id: CustomerId = asyncio.run(add_customer(factory, self.tenant_id))
        self.index = IndexInvoice(factory, FakeEmbeddings())
        self._sequence = 0

    def issue(self, invoice_id: InvoiceId) -> Invoice:
        self._sequence += 1
        clock = FrozenClock(ISSUED_AT.replace(minute=self._sequence))
        return asyncio.run(
            DirectIssue(self.factory, clock).execute(self.tenant_id, invoice_id)
        ).invoice

    def add(self, invoice: Invoice) -> InvoiceId:
        async def add() -> None:
            async with self.factory() as uow:
                await uow.set_tenant(self.tenant_id)
                await uow.invoices.add_draft(invoice)
                await uow.commit()

        asyncio.run(add())
        return invoice.id

    def full(self, customer_id: CustomerId | None = None) -> Invoice:
        draft = draft_invoice(self.tenant_id, customer_id or self.customer_id)
        return self.issue(self.add(draft))

    def substitution_of(self, original: Invoice) -> Invoice:
        difference = corrective_of(self.tenant_id, self.customer_id, original)
        rectified = tuple(
            replace(
                item,
                rectified_base=original.totals.base,
                rectified_tax=original.totals.tax,
            )
            for item in difference.rectified
        )
        substitution = replace(
            difference,
            correction_type=CorrectionType.SUBSTITUTION,
            rectified=rectified,
        )
        return self.issue(self.add(substitution))

    def run(self, invoice_id: InvoiceId):
        return asyncio.run(self.index.execute(self.tenant_id, invoice_id))

    @property
    def queued(self) -> list[tuple[TenantId, InvoiceId]]:
        return list(self.factory.state.queued_invoice_indexing.values())

    @property
    def indexed(self) -> set[object]:
        return set(self.factory.state.search_index)


def test_al_emitir_una_completa_se_encola_su_indexado_en_la_misma_transaccion():
    scene = Scene()
    invoice = scene.full()

    assert scene.queued == [(scene.tenant_id, invoice.id)]


def test_una_rectificativa_por_diferencias_no_se_encola_ni_se_indexa():
    scene = Scene()
    original = scene.full()
    corrective_id = asyncio.run(
        add_corrective_draft(scene.factory, scene.tenant_id, scene.customer_id, original)
    )
    corrective = scene.issue(corrective_id)

    assert scene.queued == [(scene.tenant_id, original.id)]
    assert scene.run(corrective.id).status is IndexingStatus.NOT_INDEXED
    assert scene.indexed == set()


def test_indexa_la_emitida_con_sus_vectores():
    scene = Scene()
    invoice = scene.full()

    result = scene.run(invoice.id)

    assert (result.status, result.chunks, result.with_vectors) == (IndexingStatus.INDEXED, 3, True)
    stored = scene.factory.state.search_index[invoice.id]
    assert {c.invoice_id for c in stored.chunks} == {invoice.id}
    assert stored.vectors is not None
    assert f"invoice-index:{invoice.id}" in scene.factory.lock_log


def test_un_borrador_o_una_factura_que_no_existe_no_se_indexan():
    scene = Scene()
    draft_id = scene.add(draft_invoice(scene.tenant_id, scene.customer_id))

    assert scene.run(draft_id).status is IndexingStatus.NOT_SENT
    assert scene.run(InvoiceId(uuid4())).status is IndexingStatus.NOT_SENT
    assert scene.indexed == set()


def test_la_sustituta_ocupa_el_sitio_de_la_sustituida():
    scene = Scene()
    original = scene.full()
    scene.run(original.id)

    substitution = scene.substitution_of(original)

    assert scene.queued[-1] == (scene.tenant_id, substitution.id)
    assert scene.run(substitution.id).status is IndexingStatus.INDEXED
    assert scene.indexed == {substitution.id}
    # Las dos bloqueadas, en orden: así se espera al indexado de la sustituida.
    locks = [entry for entry in scene.factory.lock_log if entry.startswith("invoice-index:")]
    assert locks[-2:] == [
        f"invoice-index:{item}" for item in sorted({original.id, substitution.id}, key=str)
    ]

    # Si el indexado de la sustituida llega después, ya no escribe nada.
    assert scene.run(original.id).status is IndexingStatus.SUPERSEDED
    assert scene.indexed == {substitution.id}


def test_reindexar_la_cuenta_incluye_sus_facturas():
    scene = Scene()
    original = scene.full()
    substitution = scene.substitution_of(original)
    corrective_id = asyncio.run(
        add_corrective_draft(scene.factory, scene.tenant_id, scene.customer_id, substitution)
    )
    scene.issue(corrective_id)
    history = IndexHistoricalDocument(scene.factory, FakeEmbeddings())

    report = asyncio.run(
        ReindexAccount(scene.factory, history, None, scene.index).execute(scene.tenant_id)
    )

    # La sustituida cuenta, pero no se indexa; la de diferencias ni se mira.
    assert (report.documents, report.indexed) == (2, 1)
    assert scene.indexed == {substitution.id}


@pytest.mark.req("RN-F-06")
def test_al_cambiar_el_nombre_del_cliente_se_reindexan_sus_facturas():
    scene = Scene()
    mine = scene.full()
    other = asyncio.run(add_customer(scene.factory, scene.tenant_id, tax_id=synthetic_dni(7)))
    scene.full(other)
    scene.add(draft_invoice(scene.tenant_id, scene.customer_id))
    scene.factory.state.queued_invoice_indexing.clear()
    customer = scene.factory.state.customers[scene.customer_id]

    asyncio.run(
        UpdateCustomer(scene.factory, FakeSubscriptions()).execute(
            scene.tenant_id,
            scene.customer_id,
            name="Cliente Renombrado",
            tax_id=customer.tax_id,
            address=customer.address,
            lock_version=customer.lock_version,
        )
    )

    assert scene.queued == [(scene.tenant_id, mine.id)]
