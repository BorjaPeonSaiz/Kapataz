"""Indexar un documento aprobado del histórico para la búsqueda (ADR-007, RN-08).

Lo ejecuta el worker (cola «indexado», ADR-026) cuando se aprueba un documento,
y la orden de reindexado para toda una cuenta. Dos transacciones, con el
cálculo de los vectores en medio, para no tener una transacción abierta
mientras la CPU trabaja:

1. Se lee el histórico del documento. Si no tiene (no está aprobado, o lo han
   excluido), no hay nada que indexar.
2. Se trocea (``chunk_historical``) y se calculan los vectores con el modelo
   en uso. Si el modelo no está o falla, se indexa solo el texto y el
   resultado lo dice (``vector_failure``), para que quien lo llama lo
   registre: la búsqueda de texto sigue encontrándolo, y la orden de
   reindexado lo completa cuando el modelo vuelva.
3. Se bloquea el histórico con ``FOR SHARE`` y se sustituyen sus fragmentos.
   Si ya no es el mismo histórico (excluido, o excluido y aprobado de nuevo,
   que encola su propio indexado), no se escribe nada.

La exclusión borra el histórico con el documento bloqueado ``FOR UPDATE``: su
``DELETE`` espera al ``FOR SHARE`` del paso 3 y se lleva los fragmentos en
cascada, o llega antes y el paso 3 ya no encuentra el histórico. En ningún
orden quedan fragmentos de un documento excluido (RN-08).

El resultado solo lleva estado, conteos y el tipo de un fallo: nada del texto.
"""

from dataclasses import dataclass
from enum import StrEnum

from kapataz.application.ports.embeddings import EmbeddingError, EmbeddingPort, Vector
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.search.chunking import chunk_historical
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId


class IndexingStatus(StrEnum):
    INDEXED = "indexado"
    # El documento no tiene histórico (no está aprobado o lo han excluido).
    NOT_APPROVED = "sin_historico"
    # El presupuesto de la app no existe o nunca se ha enviado (``IndexQuote``), o
    # la factura no existe o no está emitida (``IndexInvoice``).
    NOT_SENT = "sin_enviar"
    # Una factura emitida de las que no se indexan: anticipo, certificación o
    # rectificativa por diferencias (``IndexInvoice``).
    NOT_INDEXED = "no_se_indexa"
    # Ha cambiado entre la lectura y la escritura (otro histórico u otra versión
    # enviada): otro indexado lo hará.
    SUPERSEDED = "sustituido"


@dataclass(frozen=True, slots=True)
class IndexingResult:
    status: IndexingStatus
    chunks: int = 0
    # Si los fragmentos llevan vector (False: solo texto).
    with_vectors: bool = False
    # Tipo del error del modelo de embeddings, si lo hubo: se indexó solo el texto.
    vector_failure: str | None = None


class IndexHistoricalDocument:
    """``embeddings`` None: sin modelo configurado, se indexa solo el texto."""

    def __init__(self, uow_factory: UnitOfWorkFactory, embeddings: EmbeddingPort | None) -> None:
        self._uow_factory = uow_factory
        self._embeddings = embeddings

    async def execute(self, tenant_id: TenantId, document_id: SourceDocumentId) -> IndexingResult:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            historical = await uow.historical.get_for_document(document_id)
        if historical is None:
            return IndexingResult(IndexingStatus.NOT_APPROVED)

        chunks = chunk_historical(historical)
        vectors, failure = await vectors_of(self._embeddings, [chunk.text for chunk in chunks])
        model = None if vectors is None or self._embeddings is None else self._embeddings.model

        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.search_index.lock_historical(document_id)
            if current is None:
                return IndexingResult(IndexingStatus.NOT_APPROVED)
            if current != historical.id:
                return IndexingResult(IndexingStatus.SUPERSEDED)
            await uow.search_index.replace_document(
                historical.id, chunks, vectors=vectors, model=model
            )
            await uow.commit()
        return IndexingResult(
            IndexingStatus.INDEXED,
            chunks=len(chunks),
            with_vectors=vectors is not None,
            vector_failure=failure,
        )


async def vectors_of(
    embeddings: EmbeddingPort | None, texts: list[str]
) -> tuple[tuple[Vector, ...] | None, str | None]:
    """Los vectores de ``texts``, o None y el tipo del error si el modelo falla.

    Todo el documento en una llamada: el adaptador decide cómo calcularlo
    (``LocalEmbeddings`` lo hace texto a texto, para que el tiempo máximo
    de la tarea pueda cortar entre uno y otro, S5-01).
    """
    if embeddings is None:
        return None, None
    try:
        vectors = await embeddings.embed_documents(texts)
    except EmbeddingError as error:
        # Solo el tipo: el mensaje no lleva el texto, pero así no depende
        # de que el adaptador lo cumpla.
        return None, type(error).__name__
    return vectors, None
