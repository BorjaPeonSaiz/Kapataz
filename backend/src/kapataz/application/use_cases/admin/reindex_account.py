"""Reindexar la búsqueda de una cuenta: su histórico, sus presupuestos y sus facturas (ADR-007).

La usa ``kapataz-admin reindex --account-id`` (decisión 9 de la fase 1 del
Bloque 5: solo por id) para cambiar de modelo de embeddings, completar los
vectores de lo que se indexó sin modelo y medir el tiempo de reindexado de la
demo (``docs/04-evaluacion-ia.md`` §4.3). Cada documento se indexa como lo
hace el worker (``IndexHistoricalDocument``), uno detrás de otro, cada uno en
sus transacciones: lo que se aprueba o se excluye mientras tanto queda bien.
Después, los presupuestos enviados con la app (``IndexQuote``) y las facturas
que ha emitido (``IndexInvoice``), igual. Sin ``index_quote`` ni
``index_invoice``, solo el histórico: así miden la búsqueda los arneses de
``docs/04`` §4.3, cuyas consultas se escribieron contra el histórico solo.

Es de administración: la cuenta la elige quien opera, así que la API no la
importa (contrato de import-linter sobre ``application.use_cases.admin``).
"""

from collections import Counter
from dataclasses import dataclass

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.search.index_document import (
    IndexHistoricalDocument,
    IndexingStatus,
)
from kapataz.application.use_cases.search.index_invoice import IndexInvoice
from kapataz.application.use_cases.search.index_quote import IndexQuote
from kapataz.domain.accounts.errors import TenantNotFoundError
from kapataz.domain.accounts.model import TenantId


@dataclass(frozen=True, slots=True)
class ReindexReport:
    """Conteos del reindexado: documentos por resultado, fragmentos y documentos sin vectores.

    Un presupuesto o una factura de la app cuentan como un documento más,
    también la factura que no se indexa porque es un anticipo o está sustituida.
    """

    documents: int
    indexed: int
    chunks: int
    without_vectors: int
    vector_failures: int


class ReindexAccount:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        index: IndexHistoricalDocument,
        index_quote: IndexQuote | None = None,
        index_invoice: IndexInvoice | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._index = index
        self._index_quote = index_quote
        self._index_invoice = index_invoice

    async def execute(self, tenant_id: TenantId) -> ReindexReport:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            if await uow.accounts.get_tenant(tenant_id) is None:
                raise TenantNotFoundError("La cuenta no existe.")
            document_ids = await uow.search_index.indexable_documents()
            quote_ids = await uow.search_index.indexable_quotes()
            invoice_ids = await uow.search_index.indexable_invoices()
        statuses: Counter[IndexingStatus] = Counter()
        chunks = without_vectors = failures = 0
        results = [await self._index.execute(tenant_id, item) for item in document_ids]
        if self._index_quote is not None:
            results += [await self._index_quote.execute(tenant_id, item) for item in quote_ids]
        if self._index_invoice is not None:
            results += [await self._index_invoice.execute(tenant_id, item) for item in invoice_ids]
        for result in results:
            statuses[result.status] += 1
            if result.status is IndexingStatus.INDEXED:
                chunks += result.chunks
                without_vectors += not result.with_vectors
                failures += result.vector_failure is not None
        return ReindexReport(
            documents=len(results),
            indexed=statuses[IndexingStatus.INDEXED],
            chunks=chunks,
            without_vectors=without_vectors,
            vector_failures=failures,
        )
