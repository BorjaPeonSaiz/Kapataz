"""Indexado de los presupuestos enviados con la app (ADR-007, «Bloque 7»; RF-PR-02).

Con la unidad de trabajo en memoria y ``FakeEmbeddings``; contra PostgreSQL,
en ``tests/integration/search/test_presupuestos_de_la_app.py``.
"""

import asyncio
from collections.abc import Sequence
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from kapataz.application.ports.embeddings import Vector
from kapataz.application.ports.search import ChunkKind
from kapataz.application.search.chunking import chunk_quote
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.quotes.send_quote import SendQuote
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.billing.errors import QuoteNotReadyToSendError
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import Quote
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import RECIPIENT_TAX_ID, add_customer, create_account
from tests.documents_support import add_approved
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.quote_support import add_quote, draft_version, quote_line

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RF-PR-02")]

# 23:30 UTC: en España ya es el día siguiente.
SENT_AT = datetime(2026, 11, 20, 23, 30, tzinfo=UTC)
LATER = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


@pytest.fixture
def factory() -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory()


@pytest.fixture
def account(factory):
    tenant_id = asyncio.run(create_account(factory))
    return tenant_id, asyncio.run(add_customer(factory, tenant_id))


def _bathroom(**changes):
    return draft_version(
        1,
        quote_line("24.50", description="Alicatado de paredes"),
        quote_line("300.00", description="Plato de ducha"),
        subject="Reforma de baño",
        **changes,
    )


async def _customer(factory, tenant_id, customer_id):
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        return await uow.customers.get(customer_id)


def _send(factory, tenant_id: TenantId, quote: Quote, at: datetime = SENT_AT) -> None:
    send = SendQuote(factory, FrozenClock(at), FakeSubscriptions())
    asyncio.run(send.execute(tenant_id, UserId(uuid4()), quote.id, quote.lock_version))


async def _revise(factory, tenant_id: TenantId, quote_id: QuoteId, concept: str) -> Quote:
    """Una versión nueva, sin enviar, con una sola línea."""
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        quote = await uow.quotes.get(quote_id)
        assert quote is not None
        version = draft_version(
            quote.revision_number, quote_line("50.00", description=concept), created_at=SENT_AT
        )
        saved = await uow.quotes.save(quote.revise(version))
        await uow.commit()
    return saved


# ------------------------------------------------------------ troceado


def test_trocea_la_version_enviada_como_un_presupuesto_del_historico(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(
        add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT, version=_bathroom())
    )
    customer = asyncio.run(_customer(factory, tenant_id, customer_id))

    document, tiles, shower = chunk_quote(quote, quote.current_version, customer)

    assert document.text == (
        "Presupuesto. Asunto: Reforma de baño. Cliente: Cliente Ejemplo. "
        "Conceptos: Alicatado de paredes; Plato de ducha."
    )
    assert (document.kind, document.line_position) == (ChunkKind.DOCUMENT, None)
    assert [(c.line_position, c.text) for c in (tiles, shower)] == [
        (0, "Reforma de baño. Alicatado de paredes"),
        (1, "Reforma de baño. Plato de ducha"),
    ]
    # Los importes son los del dominio: 12 × 24,50 y 12 × 300,00 (RN-02).
    assert [c.amount for c in (document, tiles, shower)] == [
        Money.of("3894.00"),
        Money.of("294.00"),
        Money.of("3600.00"),
    ]
    for chunk in (document, tiles, shower):
        assert chunk.quote_version_id == quote.current_version.id
        assert (chunk.historical_id, chunk.source_document_id) == (None, None)
        assert chunk.document_kind is DocumentKind.QUOTE
        assert (chunk.tenant_id, chunk.customer_id) == (tenant_id, customer_id)
        # La fecha del presupuesto es la del envío en España (D1).
        assert chunk.issue_date == date(2026, 11, 21)


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("LLM08")
def test_ningun_nif_entra_en_los_fragmentos(factory, account):
    tenant_id, customer_id = account
    printed = str(RECIPIENT_TAX_ID)
    version = draft_version(
        1,
        quote_line(description=f"Alicatado para {printed[:-1]}-{printed[-1]}"),
        subject="Obra de 48291537R",
    )
    quote = asyncio.run(
        add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT, version=version)
    )
    customer = asyncio.run(_customer(factory, tenant_id, customer_id))

    texts = " ".join(c.text for c in chunk_quote(quote, quote.current_version, customer))

    assert "Alicatado para" in texts
    assert printed[:-1] not in texts
    assert "48291537" not in texts


def test_un_borrador_no_se_trocea(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id))
    customer = asyncio.run(_customer(factory, tenant_id, customer_id))

    with pytest.raises(ValueError, match="enviada"):
        chunk_quote(quote, quote.current_version, customer)


# ------------------------------------------------------------ enviar encola


def test_enviar_encola_el_indexado_y_crear_o_revisar_no(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id))
    assert factory.state.queued_quote_indexing == {}

    _send(factory, tenant_id, quote)
    assert list(factory.state.queued_quote_indexing.values()) == [(tenant_id, quote.id)]

    asyncio.run(_revise(factory, tenant_id, quote.id, "Pintura"))
    assert len(factory.state.queued_quote_indexing) == 1


def test_un_envio_que_falla_no_encola_nada(factory, account):
    tenant_id, customer_id = account
    unpriced = draft_version(1, quote_line(None))
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id, version=unpriced))

    with pytest.raises(QuoteNotReadyToSendError):
        _send(factory, tenant_id, quote)

    assert factory.state.queued_quote_indexing == {}


# ------------------------------------------------------------ indexado


def test_indexa_la_version_enviada_con_sus_vectores(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(
        add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT, version=_bathroom())
    )
    embeddings = FakeEmbeddings()

    result = asyncio.run(IndexQuote(factory, embeddings).execute(tenant_id, quote.id))

    assert (result.status, result.chunks, result.with_vectors) == (IndexingStatus.INDEXED, 3, True)
    stored = factory.state.search_index[quote.id]
    assert stored.model == embeddings.model
    assert stored.vectors == tuple(embeddings.vector_for(c.text) for c in stored.chunks)


def test_un_borrador_no_se_indexa(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id))

    result = asyncio.run(IndexQuote(factory, FakeEmbeddings()).execute(tenant_id, quote.id))

    assert result.status is IndexingStatus.NOT_SENT
    assert factory.state.search_index == {}


@pytest.mark.req("RN-10")
def test_el_presupuesto_de_otra_cuenta_no_se_indexa(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT))
    other = asyncio.run(create_account(factory))

    result = asyncio.run(IndexQuote(factory, FakeEmbeddings()).execute(other, quote.id))

    assert result.status is IndexingStatus.NOT_SENT
    assert factory.state.search_index == {}


def test_con_una_version_nueva_sin_enviar_sigue_indexada_la_enviada(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(
        add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT, version=_bathroom())
    )
    asyncio.run(_revise(factory, tenant_id, quote.id, "Pintura"))

    asyncio.run(IndexQuote(factory, None).execute(tenant_id, quote.id))

    stored = factory.state.search_index[quote.id]
    assert {c.quote_version_id for c in stored.chunks} == {quote.current_version.id}
    assert stored.vectors is None


class _SendsMeanwhile(FakeEmbeddings):
    """Envía la versión nueva mientras se calculan los vectores de la anterior."""

    def __init__(self, factory, tenant_id: TenantId, draft: Quote) -> None:
        super().__init__()
        self._send = SendQuote(factory, FrozenClock(LATER), FakeSubscriptions())
        self._tenant_id = tenant_id
        self._draft = draft

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Vector, ...]:
        await self._send.execute(
            self._tenant_id, UserId(uuid4()), self._draft.id, self._draft.lock_version
        )
        return await super().embed_documents(texts)


def test_si_se_envia_otra_version_mientras_tanto_no_escribe_la_anterior(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT))
    draft = asyncio.run(_revise(factory, tenant_id, quote.id, "Pintura"))

    embeddings = _SendsMeanwhile(factory, tenant_id, draft)
    result = asyncio.run(IndexQuote(factory, embeddings).execute(tenant_id, quote.id))

    assert result.status is IndexingStatus.SUPERSEDED
    assert factory.state.search_index == {}
    # El envío ha encolado el suyo.
    assert list(factory.state.queued_quote_indexing.values()) == [(tenant_id, quote.id)]


@pytest.mark.req("RNF-08")
def test_con_el_modelo_caido_queda_el_texto(factory, account):
    tenant_id, customer_id = account
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT))

    result = asyncio.run(
        IndexQuote(factory, FakeEmbeddings(available=False)).execute(tenant_id, quote.id)
    )

    assert (result.status, result.with_vectors) == (IndexingStatus.INDEXED, False)
    assert result.vector_failure == "EmbeddingModelUnavailableError"
    assert factory.state.search_index[quote.id].vectors is None


# ------------------------------------------------------------ reindexado


def test_reindexar_la_cuenta_incluye_los_enviados_y_no_los_borradores(factory, account):
    tenant_id, customer_id = account
    _, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))
    sent = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SENT_AT))
    asyncio.run(add_quote(factory, tenant_id, customer_id, sequence=2))
    index = IndexHistoricalDocument(factory, FakeEmbeddings())

    # Sin ``IndexQuote``, solo el histórico: así miden los arneses de docs/04 §4.3.
    only_history = asyncio.run(ReindexAccount(factory, index).execute(tenant_id))
    assert (only_history.documents, set(factory.state.search_index)) == (1, {historical.id})

    quotes = IndexQuote(factory, FakeEmbeddings())
    report = asyncio.run(ReindexAccount(factory, index, quotes).execute(tenant_id))

    assert (report.documents, report.indexed, report.without_vectors) == (2, 2, 0)
    assert set(factory.state.search_index) == {historical.id, sent.id}
