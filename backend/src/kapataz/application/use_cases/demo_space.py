"""Contenido y resultado de la carga del espacio de demostración (RF-CF-04).

Los comparten las tres entradas de la carga: la de la cuenta de la sesión
(``LoadDemoSpace``) y las de administración, por id y por email
(``admin/``). El núcleo que escribe está en ``demo_space_loader``.
"""

from collections.abc import Callable
from dataclasses import dataclass

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.quote import Quote
from kapataz.domain.catalog.model import CatalogItem
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.documents.extraction import Extraction
from kapataz.domain.documents.source_document import OtherDocumentKind, TextSource
from kapataz.domain.redaction import name_repr
from kapataz.domain.settings.professional import Professional


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoApproved:
    """Entra aprobado, con su histórico enlazado con el cliente ``customer_id`` (RF-IN-08).

    Se aprueba con el dominio sin aceptar ningún motivo: si quedara alguno, no
    se aprueba y la carga falla entera.
    """

    extraction: Extraction
    customer_id: CustomerId


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoPurchase:
    """Entra aprobado como compra, con el proveedor de su NIF (RF-CM-01, RF-CM-02, RN-14).

    El proveedor se crea al aprobar, como en la app. Con algún motivo de
    revisión, también de «emisor dudoso», no se aprueba y la carga falla entera.
    """

    extraction: Extraction


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoPendingReview:
    """Entra extraído y esperando al usuario, como lo deja la ingesta (RF-IN-04 a RF-IN-06).

    El estado («requiere revisión» o «listo para aprobar») y sus motivos los
    calcula el dominio al registrar la extracción, no el contenido de ejemplo.
    """

    extraction: Extraction


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoDiscarded:
    """Entra descartado como «otro», con el motivo visible del dominio (RF-IN-02)."""

    other: OtherDocumentKind


type DemoDocumentOutcome = DemoApproved | DemoPurchase | DemoPendingReview | DemoDiscarded


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoImportedDocument:
    """Un PDF importado de ejemplo, propio o de un proveedor, y el estado en que entra.

    La extracción es lo impreso, que en la demostración no sale de ninguna IA
    sino de los datos de ejemplo; ``text_source`` dice si el PDF es escaneado.
    El núcleo lo da de alta, lo marca leído y lo lleva a ``outcome`` con el
    dominio, como lo haría la ingesta y la revisión.
    """

    filename: str
    content: bytes
    text_source: TextSource
    outcome: DemoDocumentOutcome

    def __repr__(self) -> str:
        return (
            f"DemoImportedDocument(filename={name_repr(self.filename)}, "
            f"bytes={len(self.content)}, "
            f"outcome={type(self.outcome).__name__})"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoContent:
    """Datos de ejemplo de un profesional, todos de la cuenta del espacio de demostración.

    ``history`` son los documentos importados, con su PDF (RF-IN-09): los
    aprobados (el histórico y las compras), los que esperan revisión y los
    descartados. Sin ellos, el espacio no tiene histórico ni compras.
    """

    professional: Professional
    customers: tuple[Customer, ...]
    catalog: tuple[CatalogItem, ...]
    quotes: tuple[Quote, ...]
    history: tuple[DemoImportedDocument, ...] = ()


# Recibe el id del espacio de demostración y devuelve su contenido.
type DemoContentBuilder = Callable[[TenantId], DemoContent]


@dataclass(frozen=True, slots=True, kw_only=True)
class LoadedDemoSpace:
    """Qué se ha cargado: ids y conteos, sin datos personales (ADR-015).

    ``historical_documents`` son los aprobados, cada uno con su histórico;
    ``purchases``, los de un proveedor aprobados como compra;
    ``documents_in_review``, los que esperan al usuario (con motivos o sin
    ellos), y ``discarded_documents``, los descartados como «otro».
    """

    parent_tenant_id: TenantId
    demo_tenant_id: TenantId
    customers: int
    catalog_items: int
    quotes: int
    historical_documents: int = 0
    purchases: int = 0
    documents_in_review: int = 0
    discarded_documents: int = 0
