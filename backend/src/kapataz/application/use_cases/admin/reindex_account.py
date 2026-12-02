"""Reindexar la búsqueda de una cuenta: todos sus documentos aprobados del histórico (ADR-007).

La usa ``kapataz-admin reindex --account-id`` (decisión 9 de la fase 1 del
Bloque 5: solo por id) para cambiar de modelo de embeddings, completar los
vectores de lo que se indexó sin modelo y medir el tiempo de reindexado de la
demo (``docs/04-evaluacion-ia.md`` §4.3). Cada documento se indexa como lo
hace el worker (``IndexHistoricalDocument``), uno detrás de otro, cada uno en
sus transacciones: lo que se aprueba o se excluye mientras tanto queda bien.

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
from kapataz.domain.accounts.errors import TenantNotFoundError
from kapataz.domain.accounts.model import TenantId


@dataclass(frozen=True, slots=True)
class ReindexReport:
    """Conteos del reindexado: documentos por resultado, fragmentos y documentos sin vectores."""

    documents: int
    indexed: int
    chunks: int
    without_vectors: int
    vector_failures: int


class ReindexAccount:
    def __init__(self, uow_factory: UnitOfWorkFactory, index: IndexHistoricalDocument) -> None:
        self._uow_factory = uow_factory
        self._index = index

    async def execute(self, tenant_id: TenantId) -> ReindexReport:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            if await uow.accounts.get_tenant(tenant_id) is None:
                raise TenantNotFoundError("La cuenta no existe.")
            document_ids = await uow.search_index.indexable_documents()
        statuses: Counter[IndexingStatus] = Counter()
        chunks = without_vectors = failures = 0
        for document_id in document_ids:
            result = await self._index.execute(tenant_id, document_id)
            statuses[result.status] += 1
            if result.status is IndexingStatus.INDEXED:
                chunks += result.chunks
                without_vectors += not result.with_vectors
                failures += result.vector_failure is not None
        return ReindexReport(
            documents=len(document_ids),
            indexed=statuses[IndexingStatus.INDEXED],
            chunks=chunks,
            without_vectors=without_vectors,
            vector_failures=failures,
        )
