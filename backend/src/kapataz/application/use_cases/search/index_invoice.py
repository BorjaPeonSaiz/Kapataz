"""Indexar una factura emitida con la app para la búsqueda (ADR-007, «Bloque 8»; RF-CO-04).

Lo ejecuta el worker (cola «indexado», ADR-026) cuando se emite una factura, y
la orden de reindexado para toda una cuenta. Sigue los pasos de ``IndexQuote``:
dos transacciones cortas con el cálculo de los vectores en medio.

- **Solo las completas y las finales.** Un anticipo no lleva trabajos, y una
  certificación repetiría los de la final. Las rectificativas por diferencias
  tampoco se indexan.
- **Una sustituida deja de salir.** Se indexa en su lugar la rectificativa
  por sustitución, si lo que sustituye se indexaba: una completa, una final u
  otra sustitución de una de ellas. Al escribirla se borran los fragmentos de
  la sustituida.
- **Una emitida no cambia:** lo que se lee al principio sigue
  valiendo al escribir, salvo que entre medias se haya emitido la
  rectificativa que la sustituye. Por eso se bloquean la factura y las que
  sustituye, y se mira entonces si ya está sustituida. Si lo está, solo se
  borran sus fragmentos: el indexado de la sustituta escribe los suyos.
"""

from kapataz.application.ports.embeddings import EmbeddingPort
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.search.chunking import chunk_invoice
from kapataz.application.use_cases.search.index_document import (
    IndexingResult,
    IndexingStatus,
    vectors_of,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import BillingPhase, CorrectionType
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice

_INDEXED_PHASES = frozenset({BillingPhase.FULL, BillingPhase.FINAL})


class IndexInvoice:
    """``embeddings`` None: sin modelo configurado, se indexa solo el texto."""

    def __init__(self, uow_factory: UnitOfWorkFactory, embeddings: EmbeddingPort | None) -> None:
        self._uow_factory = uow_factory
        self._embeddings = embeddings

    async def execute(self, tenant_id: TenantId, invoice_id: InvoiceId) -> IndexingResult:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            invoice = await uow.invoices.get(invoice_id)
            if invoice is None or not invoice.is_issued:
                return IndexingResult(IndexingStatus.NOT_SENT)
            if not await _is_indexed(uow, invoice):
                return IndexingResult(IndexingStatus.NOT_INDEXED)
            customer = await uow.customers.get(invoice.customer_id)
        if customer is None:  # pragma: no cover - la clave foránea lo impide
            return IndexingResult(IndexingStatus.NOT_SENT)

        replaces = _substituted_by(invoice)
        chunks = chunk_invoice(invoice, customer)
        vectors, failure = await vectors_of(self._embeddings, [chunk.text for chunk in chunks])
        model = None if vectors is None or self._embeddings is None else self._embeddings.model

        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            if await uow.search_index.lock_invoice(invoice_id, replaces=replaces):
                await uow.search_index.replace_invoice(invoice_id, (), vectors=None, model=None)
                await uow.commit()
                return IndexingResult(IndexingStatus.SUPERSEDED)
            await uow.search_index.replace_invoice(
                invoice_id, chunks, vectors=vectors, model=model, replaces=replaces
            )
            await uow.commit()
        return IndexingResult(
            IndexingStatus.INDEXED,
            chunks=len(chunks),
            with_vectors=vectors is not None,
            vector_failure=failure,
        )


def may_be_indexed(invoice: Invoice) -> bool:
    """Si al emitirla hay que encolar su indexado: completa, final o sustitución.

    Es lo mismo que ``SearchIndexRepository.indexable_invoices``. Si una
    sustitución se indexa de verdad lo decide después ``IndexInvoice``.
    """
    return invoice.phase_type in _INDEXED_PHASES or bool(_substituted_by(invoice))


def _substituted_by(invoice: Invoice) -> tuple[InvoiceId, ...]:
    """Las facturas que sustituye, si es una rectificativa por sustitución."""
    if (
        isinstance(invoice, CorrectiveInvoice)
        and invoice.correction_type is CorrectionType.SUBSTITUTION
    ):
        return tuple(item.invoice_id for item in invoice.rectified)
    return ()


async def _is_indexed(uow: UnitOfWork, invoice: Invoice) -> bool:
    """Si es de las que se indexan: completa, final o sustitución de una que se indexa."""
    if not isinstance(invoice, CorrectiveInvoice):
        return invoice.phase_type in _INDEXED_PHASES
    for rectified_id in _substituted_by(invoice):
        rectified = await uow.invoices.get(rectified_id)
        if rectified is not None and await _is_indexed(uow, rectified):
            return True
    return False
