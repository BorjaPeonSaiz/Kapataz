"""Indexar un presupuesto enviado con la app para la búsqueda (ADR-007, «Bloque 7»; RF-PR-02).

Lo ejecuta el worker (cola «indexado», ADR-026) cuando se envía un
presupuesto, y la orden de reindexado para toda una cuenta. Sigue los pasos de
``IndexHistoricalDocument``: dos transacciones cortas con el cálculo de los
vectores en medio.

- **Solo la última versión enviada.** Un borrador no se busca, y mientras se
  prepara una versión nueva sigue indexada la que vio el cliente. El estado no
  cuenta: un presupuesto rechazado o caducado sigue siendo un trabajo parecido.
- **Una versión enviada no cambia** (``KZQ02``), ni el cliente del presupuesto
  (``KZQ01``): lo que se lee al principio sigue valiendo al escribir, salvo que
  entre medias se haya enviado otra versión. Entonces no se escribe nada: ese
  envío encola su propio indexado.
"""

from kapataz.application.ports.embeddings import EmbeddingPort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.search.chunking import chunk_quote
from kapataz.application.use_cases.search.index_document import (
    IndexingResult,
    IndexingStatus,
    vectors_of,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId


class IndexQuote:
    """``embeddings`` None: sin modelo configurado, se indexa solo el texto."""

    def __init__(self, uow_factory: UnitOfWorkFactory, embeddings: EmbeddingPort | None) -> None:
        self._uow_factory = uow_factory
        self._embeddings = embeddings

    async def execute(self, tenant_id: TenantId, quote_id: QuoteId) -> IndexingResult:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await uow.quotes.get(quote_id)
            version = None if quote is None else quote.last_sent_version
            customer = None if quote is None else await uow.customers.get(quote.customer_id)
        if quote is None or version is None or customer is None:
            return IndexingResult(IndexingStatus.NOT_SENT)

        chunks = chunk_quote(quote, version, customer)
        vectors, failure = await vectors_of(self._embeddings, [chunk.text for chunk in chunks])
        model = None if vectors is None or self._embeddings is None else self._embeddings.model

        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            if await uow.search_index.lock_quote(quote_id) != version.id:
                return IndexingResult(IndexingStatus.SUPERSEDED)
            await uow.search_index.replace_quote(quote_id, chunks, vectors=vectors, model=model)
            await uow.commit()
        return IndexingResult(
            IndexingStatus.INDEXED,
            chunks=len(chunks),
            with_vectors=vectors is not None,
            vector_failure=failure,
        )
