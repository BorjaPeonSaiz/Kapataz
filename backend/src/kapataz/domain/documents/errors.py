"""Errores de la ingesta de documentos.

Los slugs son estables: la API los traduce a ``/problemas/<slug>`` (RFC 9457).
"""

from datetime import datetime
from typing import TYPE_CHECKING

from kapataz.domain.errors import DomainError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from kapataz.domain.documents.ids import SourceDocumentId
    from kapataz.domain.documents.review import ReviewReason


class InvalidSourceDocumentError(DomainError):
    slug = "documento-no-valido"


class InvalidDocumentTransitionError(DomainError):
    """El cambio de estado pedido no está permitido desde el estado actual del documento."""

    slug = "cambio-de-estado-de-documento-no-permitido"


class InvalidExtractionError(DomainError):
    """La extracción no se puede representar: un estado imposible, no un dato que no cuadra.

    Lo que no cuadra se guarda tal cual y se marca para revisión (RF-IN-05); este
    error es para lo que no tiene sentido, como un presupuesto con vencimiento.
    """

    slug = "extraccion-no-valida"


class InvalidHistoricalDocumentError(DomainError):
    slug = "historico-no-valido"


class ApprovalBlockedError(DomainError):
    """RF-IN-06: quedan motivos de revisión sin corregir o sin aceptar expresamente.

    ``reasons`` lleva los motivos pendientes para que la pantalla de revisión
    los señale sin interpretar el texto.
    """

    slug = "aprobacion-bloqueada"

    def __init__(self, reasons: "Sequence[ReviewReason]") -> None:
        self.reasons = tuple(reasons)
        details = "; ".join(reason.detail for reason in self.reasons)
        super().__init__(f"No se puede aprobar todavía: {details}.")


class DuplicateDocumentError(DomainError):
    """RF-IN-07: la cuenta ya tiene un documento con el mismo hash de contenido.

    Lleva el documento existente y su fecha para el aviso «Este PDF ya está
    importado el 02/11/2026. [Ver el existente]».
    """

    slug = "documento-duplicado"

    def __init__(self, existing_id: "SourceDocumentId", uploaded_at: datetime) -> None:
        self.existing_id = existing_id
        self.uploaded_at = uploaded_at
        super().__init__(f"Este PDF ya está importado el {uploaded_at:%d/%m/%Y}.")
