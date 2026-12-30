"""Contenido y resultado de la carga del espacio de demostración (RF-CF-04).

Los comparten las tres entradas de la carga: la de la cuenta de la sesión
(``LoadDemoSpace``) y las de administración, por id y por email
(``admin/``). El núcleo que escribe está en ``demo_space_loader``, y lo que
viene después, los envíos y las emisiones, en ``demo_space_billing``.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from enum import StrEnum
from typing import Final, Protocol

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.payment import PaymentMethod
from kapataz.domain.billing.quote import Quote
from kapataz.domain.catalog.model import CatalogItem
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.documents.extraction import Extraction
from kapataz.domain.documents.source_document import OtherDocumentKind, TextSource
from kapataz.domain.redaction import name_repr
from kapataz.domain.settings.professional import Professional
from kapataz.domain.spain_time import SPAIN_TIMEZONE


class DemoTrade(StrEnum):
    """Los oficios con datos de ejemplo (ADR-020). Los valores viajan en la API."""

    ELECTRICIAN = "electricista"
    BRICKLAYER = "albanil"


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
class DemoPayment:
    """Un cobro de una factura de ejemplo (RF-FA-06)."""

    paid_at: date
    amount: Money
    method: PaymentMethod


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoInvoice:
    """Una factura que emite la app al cargar: su borrador, el número esperado y sus cobros.

    Se emite en la fecha del borrador (``draft.created_at``).
    """

    draft: Invoice
    number: DocumentNumber
    payments: tuple[DemoPayment, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoBilling:
    """Lo que se hace con los casos de uso de la app cuando el contenido ya está cargado.

    ``quotes_to_send`` son borradores de ``DemoContent.quotes``, y cada uno se envía en su fecha
    (``created_at``). ``invoices`` van por fecha de emisión, el orden en que se numeran.
    """

    quotes_to_send: tuple[Quote, ...] = ()
    invoices: tuple[DemoInvoice, ...] = ()

    @property
    def payment_count(self) -> int:
        return sum(len(item.payments) for item in self.invoices)


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoContent:
    """Datos de ejemplo de un profesional, todos de la cuenta del espacio de demostración.

    ``history`` son los documentos importados, con su PDF (RF-IN-09): los
    aprobados (el histórico y las compras), los que esperan revisión y los
    descartados. Sin ellos, el espacio no tiene histórico ni compras.
    ``billing`` no lo escribe el núcleo: lo hace después ``demo_space_billing``.
    """

    professional: Professional
    customers: tuple[Customer, ...]
    catalog: tuple[CatalogItem, ...]
    quotes: tuple[Quote, ...]
    history: tuple[DemoImportedDocument, ...] = ()
    billing: DemoBilling = DemoBilling()


# Los datos de ejemplo traen días; la hora de todo es las 9:00 en España.
_START_OF_DAY: Final = time(9)


def start_of_day(day: date) -> datetime:
    return datetime.combine(day, _START_OF_DAY, tzinfo=SPAIN_TIMEZONE)


# Cargas por usuario y minuto: cada una son segundos de disco y de base de datos.
MAX_DEMO_LOADS_PER_MINUTE: Final = 5
# Cargas a la vez en el proceso: cada una ocupa una conexión mientras guarda los PDF.
MAX_CONCURRENT_DEMO_LOADS: Final = 2

# Recibe el id del espacio de demostración y devuelve su contenido.
type DemoContentBuilder = Callable[[TenantId], DemoContent]


class DemoDatasetPort(Protocol):
    """Los datos de ejemplo que lleva la app (ADR-020, decisión 7)."""

    def content(self, trade: DemoTrade, tenant_id: TenantId) -> DemoContent:
        """El contenido de ese oficio, en ``tenant_id``. Lee ficheros: no en el bucle."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class LoadedDemoSpace:
    """Qué se ha cargado: ids y conteos, sin datos personales (ADR-015).

    ``historical_documents`` son los aprobados, cada uno con su histórico;
    ``purchases``, los de un proveedor aprobados como compra;
    ``documents_in_review``, los que esperan al usuario (con motivos o sin
    ellos), y ``discarded_documents``, los descartados como «otro».
    ``billing`` es lo que queda por enviar y emitir, y ``loaded_at``, la hora de
    la carga, que la distingue de otra del mismo espacio (``finish_demo_load``).
    """

    parent_tenant_id: TenantId
    demo_tenant_id: TenantId
    loaded_at: datetime
    customers: int
    catalog_items: int
    quotes: int
    historical_documents: int = 0
    purchases: int = 0
    documents_in_review: int = 0
    discarded_documents: int = 0
    billing: DemoBilling = field(default=DemoBilling(), repr=False)
