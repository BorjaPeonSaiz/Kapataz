"""Indexado de un documento aprobado y su enganche con aprobar y excluir (ADR-007, RN-08).

Con la unidad de trabajo en memoria y ``FakeEmbeddings``; la concurrencia real
con PostgreSQL está en ``tests/integration/search/test_indexado.py``.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence

import pytest

from kapataz.application.ports.embeddings import EmbeddingModelUnavailableError, Vector
from kapataz.application.search.chunking import chunk_historical
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.documents.reopen_document import ReopenDocument
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.domain.documents.errors import InvalidDocumentTransitionError
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import add_approved, add_in_review
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RF-CO-04")


@pytest.fixture
def factory() -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory()


def _account(factory):
    tenant_id = asyncio.run(create_account(factory))
    return tenant_id, asyncio.run(add_customer(factory, tenant_id))


class _HookedEmbeddings(FakeEmbeddings):
    """Ejecuta ``hook`` mientras calcula los vectores: lo que pasa entre leer y escribir."""

    def __init__(self, hook: Callable[[], Awaitable[object]]) -> None:
        super().__init__()
        self._hook: Callable[[], Awaitable[object]] | None = hook

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Vector, ...]:
        hook, self._hook = self._hook, None
        if hook is not None:
            await hook()
        return await super().embed_documents(texts)


# ------------------------------------------------------------ indexado


def test_indexa_los_fragmentos_con_sus_vectores_y_su_modelo(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))
    embeddings = FakeEmbeddings()

    result = asyncio.run(
        IndexHistoricalDocument(factory, embeddings).execute(tenant_id, document.id)
    )

    expected = chunk_historical(historical)
    assert (result.status, result.chunks, result.with_vectors) == (
        IndexingStatus.INDEXED,
        len(expected),
        True,
    )
    stored = factory.state.search_index[historical.id]
    assert stored.chunks == expected
    assert stored.model == embeddings.model
    assert stored.vectors == tuple(embeddings.vector_for(chunk.text) for chunk in expected)
    assert embeddings.documents == [chunk.text for chunk in expected]


def test_reindexar_sustituye_y_no_duplica(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))
    index = IndexHistoricalDocument(factory, FakeEmbeddings())

    asyncio.run(index.execute(tenant_id, document.id))
    asyncio.run(index.execute(tenant_id, document.id))

    assert list(factory.state.search_index) == [historical.id]


@pytest.mark.req("RN-08")
def test_un_documento_sin_aprobar_no_se_indexa(factory) -> None:
    tenant_id, _ = _account(factory)
    document = asyncio.run(add_in_review(factory, tenant_id))

    result = asyncio.run(
        IndexHistoricalDocument(factory, FakeEmbeddings()).execute(tenant_id, document.id)
    )

    assert result.status is IndexingStatus.NOT_APPROVED
    assert factory.state.search_index == {}


def test_sin_modelo_configurado_solo_el_texto(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))

    result = asyncio.run(IndexHistoricalDocument(factory, None).execute(tenant_id, document.id))

    assert (result.with_vectors, result.vector_failure) == (False, None)
    stored = factory.state.search_index[historical.id]
    assert (stored.vectors, stored.model) == (None, None)


def test_si_el_modelo_falla_indexa_el_texto_y_lo_dice(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))

    result = asyncio.run(
        IndexHistoricalDocument(factory, FakeEmbeddings(available=False)).execute(
            tenant_id, document.id
        )
    )

    assert result.status is IndexingStatus.INDEXED
    assert result.with_vectors is False
    assert result.vector_failure == EmbeddingModelUnavailableError.__name__
    assert factory.state.search_index[historical.id].vectors is None


@pytest.mark.req("RN-10")
def test_no_indexa_un_documento_de_otra_cuenta(factory) -> None:
    tenant_id, customer_id = _account(factory)
    other, _ = _account(factory)
    document, _ = asyncio.run(add_approved(factory, tenant_id, customer_id))

    result = asyncio.run(
        IndexHistoricalDocument(factory, FakeEmbeddings()).execute(other, document.id)
    )

    assert result.status is IndexingStatus.NOT_APPROVED
    assert factory.state.search_index == {}


def test_bloquea_el_historico_antes_de_escribir(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))

    asyncio.run(IndexHistoricalDocument(factory, FakeEmbeddings()).execute(tenant_id, document.id))

    assert f"historical-share:{historical.id}" in factory.lock_log


# ------------------------------------------------------------ exclusión a mitad (RN-08)


@pytest.mark.req("RN-08")
def test_excluido_mientras_se_calculan_los_vectores_no_deja_fragmentos(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, _ = asyncio.run(add_approved(factory, tenant_id, customer_id))
    exclude = ExcludeDocument(factory, FakeSubscriptions())
    embeddings = _HookedEmbeddings(lambda: exclude.execute(tenant_id, document.id))

    result = asyncio.run(
        IndexHistoricalDocument(factory, embeddings).execute(tenant_id, document.id)
    )

    assert result.status is IndexingStatus.NOT_APPROVED
    assert factory.state.search_index == {}


@pytest.mark.req("RN-08")
def test_excluido_y_aprobado_otra_vez_mientras_tanto_no_escribe_el_viejo(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, old = asyncio.run(add_approved(factory, tenant_id, customer_id))
    subscriptions = FakeSubscriptions()

    async def exclude_and_approve_again() -> None:
        await ExcludeDocument(factory, subscriptions).execute(tenant_id, document.id)
        await ReopenDocument(factory, subscriptions).execute(tenant_id, document.id)
        await ApproveDocument(factory, FrozenClock(SEED_AT), subscriptions).execute(
            tenant_id, document.id, customer_id=customer_id
        )

    embeddings = _HookedEmbeddings(exclude_and_approve_again)
    result = asyncio.run(
        IndexHistoricalDocument(factory, embeddings).execute(tenant_id, document.id)
    )

    assert result.status is IndexingStatus.SUPERSEDED
    assert old.id not in factory.state.search_index
    # La nueva aprobación ha encolado su propio indexado.
    assert list(factory.state.queued_indexing.values()) == [(tenant_id, document.id)]


@pytest.mark.req("RN-08")
def test_excluir_retira_los_fragmentos(factory) -> None:
    tenant_id, customer_id = _account(factory)
    document, historical = asyncio.run(add_approved(factory, tenant_id, customer_id))
    asyncio.run(IndexHistoricalDocument(factory, FakeEmbeddings()).execute(tenant_id, document.id))
    assert historical.id in factory.state.search_index

    asyncio.run(ExcludeDocument(factory, FakeSubscriptions()).execute(tenant_id, document.id))

    assert historical.id not in factory.state.search_index


# ------------------------------------------------------------ enganche con aprobar


@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_aprobar_encola_el_indexado_en_la_misma_transaccion(factory, kind) -> None:
    tenant_id, _ = _account(factory)
    document = asyncio.run(add_in_review(factory, tenant_id, kind))

    asyncio.run(
        ApproveDocument(factory, FrozenClock(SEED_AT), FakeSubscriptions()).execute(
            tenant_id, document.id
        )
    )

    assert list(factory.state.queued_indexing.values()) == [(tenant_id, document.id)]
    # La ingesta no se vuelve a encolar.
    assert factory.state.queued == {}


def test_una_aprobacion_que_falla_no_encola_nada(factory) -> None:
    tenant_id, _ = _account(factory)
    document = asyncio.run(add_in_review(factory, tenant_id))
    approve = ApproveDocument(factory, FrozenClock(SEED_AT), FakeSubscriptions())
    asyncio.run(approve.execute(tenant_id, document.id))
    factory.state.queued_indexing.clear()

    with pytest.raises(InvalidDocumentTransitionError):
        asyncio.run(approve.execute(tenant_id, document.id))

    assert factory.state.queued_indexing == {}


# ------------------------------------------------------------ reindexado de una cuenta


def test_reindexar_la_cuenta_cuenta_los_que_quedan_sin_vectores(factory) -> None:
    tenant_id, customer_id = _account(factory)
    for kind in (DocumentKind.INVOICE, DocumentKind.QUOTE):
        asyncio.run(add_approved(factory, tenant_id, customer_id, kind))
    asyncio.run(add_in_review(factory, tenant_id))
    index = IndexHistoricalDocument(factory, FakeEmbeddings(available=False))

    report = asyncio.run(ReindexAccount(factory, index).execute(tenant_id))

    assert (report.documents, report.indexed) == (2, 2)
    assert (report.without_vectors, report.vector_failures) == (2, 2)
    assert report.chunks == sum(len(d.chunks) for d in factory.state.search_index.values())
