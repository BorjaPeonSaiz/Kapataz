"""Cola de ingesta (ADR-026) y el punto de enganche de la clasificación y la extracción.

``IngestionQueue`` encola en la transacción de la unidad de trabajo: si la
transacción no se confirma, no hay tarea; si se confirma, la tarea existe
(ADR-026, «la tarea se encola en la misma transacción que crea el dato»).

``DocumentInterpreterPort`` es lo que hace la fase 3 del Bloque 4 con el texto
leído: clasificar el documento (RF-IN-02) y extraer sus campos (RF-IN-03,
RF-IN-04) con Claude, después de seudonimizar (RN-11). La tarea de la cola ya
lo llama; hasta entonces, el adaptador no interpreta y el documento queda leído.
"""

from dataclasses import dataclass
from typing import Protocol

from kapataz.application.use_cases.read_document_text import DocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import Extraction
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import SuspiciousContent
from kapataz.domain.documents.source_document import (
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
)


class IngestionQueue(Protocol):
    async def enqueue(self, tenant_id: TenantId, document_id: SourceDocumentId) -> None:
        """Encola la ingesta del documento en la transacción en curso.

        Ninguna cuenta acapara la cola: las tareas de una cuenta con muchas
        pendientes ceden el paso a las de las demás (ADR-026).
        """
        ...


@dataclass(frozen=True, slots=True)
class DiscardAsOther:
    """El documento no es una factura emitida ni un presupuesto (RF-IN-02)."""

    other: OtherDocumentKind


@dataclass(frozen=True, slots=True)
class ExtractedDocument:
    """La extracción del modelo y lo sospechoso que se haya encontrado (RF-IN-05)."""

    extraction: Extraction
    suspicious_content: tuple[SuspiciousContent, ...] = ()


type Interpretation = DiscardAsOther | ExtractedDocument


class InterpretationFailedError(Exception):
    """La interpretación no ha salido. ``reason`` dice por qué y si se reintenta.

    Sin nada del documento: el mensaje es el del motivo y se puede registrar.
    """

    def __init__(self, reason: FailureReason) -> None:
        self.reason = reason
        super().__init__(reason.message)


class DocumentInterpreterPort(Protocol):
    async def interpret(
        self, document: SourceDocument, text: DocumentText
    ) -> Interpretation | None:
        """Clasifica el documento leído y, si es factura o presupuesto, lo extrae.

        ``document.kind`` viene fijado si el usuario rescató un descartado: se
        extrae como esa clase sin volver a clasificar. ``None`` significa que
        no hay intérprete todavía (fase 2): el documento se queda leído. Lanza
        ``InterpretationFailedError`` si falla.
        """
        ...
