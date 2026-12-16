"""SearchPort: búsqueda híbrida de trabajos parecidos (RF-CO-04, ADR-007).

La búsqueda combina dos listas sobre los fragmentos (``chunks``) de los
documentos aprobados del histórico (RN-08) y de los presupuestos que la app ha
enviado, en su última versión enviada (ADR-007, «Bloque 7»):

- **texto**, en español con ``unaccent``: encuentra nombres propios y
  términos exactos («magnetotérmico», el nombre de un cliente);
- **vectores** del modelo en uso (``EmbeddingPort``): encuentra paráfrasis
  («baño completo» y «reforma integral de aseo»).

Las dos se agrupan por documento y se fusionan con RRF, k = 60
(``application.search.fusion``). Cada resultado es un **documento**, la unidad
de relevancia de la evaluación (``docs/04-evaluacion-ia.md`` §4.3), con los
fragmentos que lo han traído.

- **Cuenta:** la que recibe ``SearchPort.search``, que es siempre la del
  usuario autenticado o la de la tarea, nunca un dato de la consulta: no puede
  llegar del modelo ni del cliente (RN-10). La búsqueda la fija en su propia
  transacción, de solo lectura, y RLS la vuelve a aplicar.
- **Sin vectores, solo texto:** si el modelo de embeddings no carga o falla,
  la búsqueda sigue solo por texto y lo dice en ``SearchResult.mode``
  (ADR-007, ajuste 1). El adaptador lo registra sin el texto de la consulta.
- **Sin datos en logs:** el texto de la consulta y el de los fragmentos no
  salen en el ``repr``.

El indexado escribe con ``SearchIndexRepository`` (en la unidad de trabajo) y
se encola con ``IndexingQueue`` en la misma transacción que aprueba el
documento o envía el presupuesto (ADR-026).
"""

__all__ = [
    "DEFAULT_RESULTS",
    "MAX_QUERY_LENGTH",
    "MAX_RESULTS",
    "Chunk",
    "ChunkKind",
    "IndexingQueue",
    "MatchedChunk",
    "SearchFilters",
    "SearchHit",
    "SearchIndexRepository",
    "SearchMode",
    "SearchOrigin",
    "SearchPort",
    "SearchQuery",
    "SearchResult",
    "SearchedDocumentId",
]

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final, Protocol

from kapataz.application.ports.embeddings import EmbeddingModel, Vector
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId, QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import HistoricalInvoiceId, HistoricalQuoteId, SourceDocumentId

# ``buscar_trabajos_similares`` devuelve 5 resultados: es también el corte de
# recall@5 y MRR@5 (Borja, 01/12/2026; docs/04 §4.3).
DEFAULT_RESULTS: Final = 5
MAX_RESULTS: Final = 20
MAX_QUERY_LENGTH: Final = 500


# Lo que devuelve la búsqueda: un documento importado o un presupuesto de la app.
type SearchedDocumentId = SourceDocumentId | QuoteId


class SearchOrigin(StrEnum):
    """De dónde sale un documento encontrado, y por tanto de qué es su id."""

    # Un documento importado y aprobado: el id es el de ``source_documents``.
    HISTORICAL = "historical"
    # Un presupuesto enviado con la app: el id es el de ``quotes``.
    APP_QUOTE = "app_quote"


class ChunkKind(StrEnum):
    """De qué parte del documento sale un fragmento. El valor es el de ``chunks.chunk_kind``."""

    # El documento entero: tipo, asunto, cliente y conceptos.
    DOCUMENT = "document"
    # Una línea significativa: el asunto del trabajo, si consta, y el texto de la línea.
    LINE = "line"


@dataclass(frozen=True, slots=True, kw_only=True)
class Chunk:
    """Un fragmento listo para indexar: texto y metadatos para filtrar en SQL.

    Lo produce ``application.search.chunking`` (``chunk_historical`` o
    ``chunk_quote``). ``amount`` es la base imponible: la del documento (suma
    del desglose) en el fragmento del documento y la de la línea en el de cada
    línea. Es lo que se aprobó o se envió, nunca un cálculo del modelo (RN-02).

    Sale de uno de los dos orígenes, y solo de uno:

    - ``historical_id``: la factura o el presupuesto del histórico, con su
      documento importado (``source_document_id``). ``chunks`` se borra en
      cascada con él (RN-08);
    - ``quote_version_id``: la versión enviada de un presupuesto de la app.

    ``line_position`` es la posición de la línea en su documento, desde 0
    (como ``historical_lines.position``), o None en el fragmento del documento.
    """

    tenant_id: TenantId
    source_document_id: SourceDocumentId | None = None
    historical_id: HistoricalInvoiceId | HistoricalQuoteId | None = None
    quote_version_id: QuoteVersionId | None = None
    line_position: int | None
    kind: ChunkKind
    text: str = field(repr=False)
    document_kind: DocumentKind
    customer_id: CustomerId
    issue_date: date
    amount: Money

    def __post_init__(self) -> None:
        if (self.historical_id is None) == (self.quote_version_id is None) or (
            self.historical_id is None
        ) != (self.source_document_id is None):
            msg = "Un fragmento sale del histórico, con su documento, o de un presupuesto."
            raise ValueError(msg)


class SearchMode(StrEnum):
    """Cómo se ha resuelto la búsqueda."""

    HYBRID = "hybrid"
    # El modelo de embeddings no estaba disponible: solo texto (ADR-007, ajuste 1).
    TEXT_ONLY = "text_only"


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchFilters:
    """Filtros que se aplican en SQL, antes de ordenar. Todos opcionales.

    Las fechas son de emisión del documento y los dos extremos se incluyen.
    """

    customer_id: CustomerId | None = None
    kind: DocumentKind | None = None
    issued_from: date | None = None
    issued_to: date | None = None

    def __post_init__(self) -> None:
        if self.kind is DocumentKind.OTHER:
            raise ValueError("Solo se buscan facturas y presupuestos.")
        if (
            self.issued_from is not None
            and self.issued_to is not None
            and self.issued_from > self.issued_to
        ):
            raise ValueError("La fecha inicial no puede ser posterior a la final.")


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchQuery:
    """Texto que se busca, filtros y número de documentos que se devuelven."""

    text: str = field(repr=False)
    filters: SearchFilters = field(default_factory=SearchFilters)
    limit: int = DEFAULT_RESULTS

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("La consulta no puede estar vacía.")
        if len(self.text) > MAX_QUERY_LENGTH:
            msg = f"La consulta admite {MAX_QUERY_LENGTH} caracteres."
            raise ValueError(msg)
        if not 1 <= self.limit <= MAX_RESULTS:
            msg = f"Se piden entre 1 y {MAX_RESULTS} resultados."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class MatchedChunk:
    """Un fragmento que ha traído el documento, con su posición en cada lista.

    ``line_position`` identifica el fragmento dentro de su documento: None en
    el del documento y, en el de una línea, su posición (desde 0, como
    ``Chunk.line_position``). ``text_rank`` y ``vector_rank`` son su
    posición (desde 1) en la lista de texto y en la de vectores; None si esa
    lista no lo trae. ``amount`` es la base imponible del documento o de la
    línea, tal como se aprobó: nunca la calcula el modelo (RN-02).
    """

    line_position: int | None
    kind: ChunkKind
    text: str = field(repr=False)
    amount: Money
    text_rank: int | None
    vector_rank: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchHit:
    """Un documento encontrado, con su puntuación RRF.

    ``origin`` dice si es un documento importado o un presupuesto enviado con
    la app, y ``document_id`` es el id de ese documento o de ese presupuesto.
    De un presupuesto de la app vienen además su número y su estado de ahora,
    para citarlo (RF-CO-03); de uno importado van a None.

    ``document_kind`` es la clase del documento (factura o presupuesto); de
    qué parte sale cada fragmento lo dice ``MatchedChunk.kind``. ``text_rank`` y
    ``vector_rank`` son la posición del documento (desde 1) en cada lista ya
    agrupada por documento; None si esa lista no lo trae. ``chunks`` va del
    fragmento mejor colocado al peor.

    ``vector_similarity`` es la similitud coseno (1 − distancia) del mejor
    fragmento del documento en la lista de vectores; None si no la trae.
    Sirve para decidir cuándo no hay ningún trabajo parecido (hueco 22).
    ``suspicious`` dice si el documento de origen tiene marcado contenido
    sospechoso en la ingesta (S5-07, LLM01): el agente lo trata con más
    cautela y el turno ya no admite escrituras (ADR-019). Un presupuesto de la
    app no tiene documento de origen, pero su texto lleva el nombre del
    cliente, que puede venir de uno: cuenta el histórico de ese cliente, como
    en las consultas (S6-06).
    """

    document_id: SearchedDocumentId
    origin: SearchOrigin
    document_kind: DocumentKind
    customer_id: CustomerId
    issue_date: date
    score: float
    text_rank: int | None
    vector_rank: int | None
    chunks: tuple[MatchedChunk, ...]
    vector_similarity: float | None = None
    suspicious: bool = False
    quote_number: str | None = None
    quote_status: QuoteStatus | None = None


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Los documentos encontrados, del más relevante al menos, y cómo se buscó."""

    hits: tuple[SearchHit, ...]
    mode: SearchMode


class SearchPort(Protocol):
    async def search(self, tenant_id: TenantId, query: SearchQuery) -> SearchResult:
        """Busca en el histórico aprobado y en los presupuestos enviados de ``tenant_id``.

        Devuelve como mucho ``query.limit`` documentos, nunca uno de otra cuenta
        (RN-10) ni uno sin aprobar o excluido (RN-08). Si el modelo de
        embeddings falla, busca solo por texto (``SearchMode.TEXT_ONLY``); no
        lanza por eso.
        """
        ...


class SearchIndexRepository(Protocol):
    """Fragmentos y vectores de la cuenta fijada en la unidad de trabajo (ADR-007)."""

    async def lock_historical(
        self, document_id: SourceDocumentId
    ) -> HistoricalInvoiceId | HistoricalQuoteId | None:
        """El id del histórico del documento, bloqueado con ``FOR SHARE`` hasta el final.

        El indexado lo pide antes de escribir los fragmentos. La exclusión borra
        el histórico, y ese borrado espera a que el indexado confirme (y se
        lleva sus fragmentos en cascada) o, si llegó antes, el indexado ya no lo
        encuentra: nunca quedan fragmentos de un documento excluido (RN-08).
        None si el documento no tiene histórico. Solo lee: el histórico no
        cambia (ADR-017).
        """
        ...

    async def indexable_documents(
        self, customer_id: CustomerId | None = None
    ) -> tuple[SourceDocumentId, ...]:
        """Los documentos con histórico (los aprobados), para reindexarlos.

        Los de toda la cuenta o, con ``customer_id``, solo los de ese cliente.
        """
        ...

    async def lock_quote(self, quote_id: QuoteId) -> QuoteVersionId | None:
        """La última versión enviada del presupuesto, con él bloqueado con ``FOR SHARE``.

        El indexado lo pide antes de escribir los fragmentos. Un envío
        simultáneo espera a que el indexado confirme y encola el suyo, o llegó
        antes y aquí se ve ya su versión: nunca quedan los fragmentos de una
        versión anterior. None si no existe en la cuenta o nunca se ha enviado.
        """
        ...

    async def indexable_quotes(self, customer_id: CustomerId | None = None) -> tuple[QuoteId, ...]:
        """Los presupuestos con alguna versión enviada, de la cuenta o de un cliente."""
        ...

    async def replace_quote(
        self,
        quote_id: QuoteId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        """Como ``replace_document``, con los fragmentos de una versión de ``quote_id``.

        Borra los de **cualquier** versión del presupuesto: solo queda
        indexada la que se escribe.
        """
        ...

    async def replace_document(
        self,
        historical_id: HistoricalInvoiceId | HistoricalQuoteId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        """Sustituye los fragmentos del documento del histórico por ``chunks``.

        Borra los anteriores (y, en cascada, sus vectores de cualquier
        modelo) e inserta los nuevos con un vector de ``model`` por fragmento,
        en el mismo orden. Sin ``vectors`` (modelo no disponible), solo el
        texto. Todos los fragmentos son de ``historical_id``.
        """
        ...


class IndexingQueue(Protocol):
    async def enqueue(self, tenant_id: TenantId, document_id: SourceDocumentId) -> None:
        """Encola el indexado del documento en la transacción en curso (ADR-026).

        Como la ingesta: solo identificadores y el reparto justo entre cuentas.
        """
        ...

    async def enqueue_quote(self, tenant_id: TenantId, quote_id: QuoteId) -> None:
        """Lo mismo, con el indexado de un presupuesto que se acaba de enviar."""
        ...
