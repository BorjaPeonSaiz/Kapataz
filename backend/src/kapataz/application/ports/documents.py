"""Repositorios de la ingesta: documentos importados e histórico (RF-IN-01 a RF-IN-09, ADR-017).

Como los de facturación (``repositories``), trabajan en la cuenta fijada en la
unidad de trabajo y un id de otra cuenta se comporta como uno que no existe.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.extraction import DocumentKind, Extraction
from kapataz.domain.documents.historical import HistoricalInvoice, HistoricalQuote
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.issuer import IssuerDoubt
from kapataz.domain.documents.review import ReviewReason, SuspiciousContent, review_reasons
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
    allows_quick_confirm,
)
from kapataz.domain.redaction import masked_repr, name_repr

type Historical = HistoricalInvoice | HistoricalQuote


@dataclass(frozen=True, slots=True)
class DocumentProgress:
    """Lo que el SSE de la ingesta enseña de un documento (fase 4): estado y motivo.

    Ni el nombre del fichero ni nada del contenido: solo lo que cambia mientras
    la cola lo procesa.
    """

    id: SourceDocumentId
    status: DocumentStatus
    kind: DocumentKind | None
    discarded_as: OtherDocumentKind | None
    failure: FailureReason | None


@dataclass(frozen=True, slots=True)
class DocumentSummary:
    """Un documento en el listado de la ingesta: su estado y cuántos motivos de revisión tiene.

    ``extraction``, ``suspicious_content``, ``issuer_doubt`` y ``duplicate_of``
    son la extracción vigente, lo sospechoso que se encontró, la duda del emisor
    y su posible duplicado, para contar los motivos de revisión con las mismas
    reglas que el detalle (``review_reasons``) y resumirlo en su tarjeta. El
    repositorio las carga para toda la página de una vez, nunca una a una.
    """

    id: SourceDocumentId
    filename: str
    status: DocumentStatus
    kind: DocumentKind | None
    discarded_as: OtherDocumentKind | None
    failure: FailureReason | None
    uploaded_at: datetime
    approved_at: datetime | None
    extraction: Extraction | None = None
    suspicious_content: tuple[SuspiciousContent, ...] = ()
    origin: DocumentOrigin = DocumentOrigin.PDF
    issuer_doubt: IssuerDoubt | None = None
    duplicate_of: SourceDocumentId | None = None

    def __repr__(self) -> str:
        # Mismo criterio que ``SourceDocument``: el nombre del fichero, con la inicial.
        return masked_repr(self, filename=name_repr)

    @property
    def review_reasons(self) -> tuple[ReviewReason, ...]:
        """Los motivos que enseñaría el detalle ahora; sin extracción, ninguno."""
        if self.extraction is None:
            return ()
        return review_reasons(
            self.extraction,
            self.suspicious_content,
            self.issuer_doubt,
            duplicate=self.duplicate_of is not None,
        )

    @property
    def quick_confirm(self) -> bool:
        return allows_quick_confirm(
            self.status, self.origin, self.review_reasons, extraction=self.extraction
        )


@dataclass(frozen=True, slots=True)
class DocumentCursor:
    """Posición en el listado, del más reciente al más antiguo: el último documento visto.

    Paginación por clave (``uploaded_at``, ``id``) y no por desplazamiento: una
    subida nueva no mueve las páginas siguientes y la consulta usa el índice
    ``ix_source_documents_tenant_id_uploaded_at`` (migración 0010).
    """

    uploaded_at: datetime
    id: SourceDocumentId


class SourceDocumentRepository(Protocol):
    async def add(self, document: SourceDocument) -> None:
        """Da de alta un documento recién subido.

        Lanza ``DuplicateDocumentError`` con el documento que ya existe si la
        cuenta tiene otro con el mismo hash de contenido (RF-IN-07), también si
        los dos se suben a la vez: la base de datos solo deja uno.
        """
        ...

    async def get(self, document_id: SourceDocumentId) -> SourceDocument | None:
        """El documento con su extracción vigente."""
        ...

    async def get_for_update(self, document_id: SourceDocumentId) -> SourceDocument | None:
        """Como ``get``, bloqueando la fila hasta el final de la transacción.

        La cola y la revisión la usan para no pisarse al cambiar el estado.
        """
        ...

    async def find_by_hash(self, content_hash: ContentHash) -> SourceDocument | None: ...

    async def find_duplicate(self, document: SourceDocument) -> SourceDocumentId | None:
        """Otro documento con el mismo emisor, número y fecha (RF-IN-05), o None.

        Solo cuentan los aprobados y, de los que siguen en revisión, los que se
        subieron antes: así, de dos iguales sin aprobar, avisa el segundo.
        """
        ...

    async def delete(self, document_id: SourceDocumentId) -> None:
        """Borra un documento descartado o fallido (S4-11). Los demás, la base de datos no deja."""
        ...

    async def save(self, document: SourceDocument) -> None:
        """Guarda el estado. Si la extracción vigente es nueva, la inserta con sus campos.

        Las extracciones anteriores no cambian: la del modelo y cada corrección
        son filas distintas (RF-IN-06).
        """
        ...

    async def progress(
        self, document_ids: Collection[SourceDocumentId]
    ) -> tuple[DocumentProgress, ...]:
        """Estado de los documentos pedidos que son de la cuenta; los demás no aparecen."""
        ...

    async def list_page(
        self,
        *,
        statuses: frozenset[DocumentStatus] | None,
        kinds: frozenset[DocumentKind] | None = None,
        after: DocumentCursor | None,
        limit: int,
    ) -> tuple[DocumentSummary, ...]:
        """Documentos de la cuenta, del más reciente al más antiguo, como mucho ``limit``.

        ``statuses`` filtra por estado y ``kinds``, por clase (None, todos).
        ``after`` es el último documento de la página anterior: se devuelven
        los que van detrás.
        """
        ...

    async def has_photos(self) -> bool:
        """Si la cuenta ha subido alguna vez fotos de un documento (RF-IN-10)."""
        ...


class HistoricalRepository(Protocol):
    """Histórico importado de solo lectura (RF-IN-09, ADR-017).

    No hay método que lo modifique: corregirlo es excluir el documento y
    aprobarlo otra vez, que crea otro. Solo cambia su cliente al confirmar una
    fusión (RF-IN-08).
    """

    async def add(self, historical: Historical) -> None:
        """Lo guarda con sus líneas y su desglose de IVA.

        En la misma transacción que aprueba su documento: la base de datos
        rechaza el histórico de un documento sin aprobar o de otra clase.
        """
        ...

    async def get_for_document(self, document_id: SourceDocumentId) -> Historical | None: ...

    async def delete_for_document(self, document_id: SourceDocumentId) -> None:
        """Lo retira al excluir su documento (RN-08), en la misma transacción."""
        ...

    async def reassign_customer(self, from_customer: CustomerId, to_customer: CustomerId) -> int:
        """Pasa al cliente ``to_customer`` todo el histórico de ``from_customer`` (RF-IN-08).

        Es lo único que cambia de un histórico. Devuelve cuántos documentos
        del histórico han cambiado de cliente.
        """
        ...
