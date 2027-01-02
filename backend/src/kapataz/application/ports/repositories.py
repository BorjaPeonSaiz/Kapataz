"""Repositorios de negocio: todos trabajan en la cuenta fijada en la unidad de trabajo.

Cada método actúa solo sobre la cuenta fijada con ``UnitOfWork.set_tenant``
(ADR-024): el código filtra por cuenta y, además, RLS lo hace en la base de
datos. Llamarlos sin cuenta fijada es un error de programación. Un id de otra
cuenta se comporta como uno que no existe (``None``): la API responde 404.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Protocol

from kapataz.application.ports.former_data import FormerDataRepository
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.billing.billing_record import BillingRecord
from kapataz.domain.billing.chain_audit import StoredChain
from kapataz.domain.billing.ids import InvoiceId, PaymentId, QuoteId, QuoteVersionId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import Payment
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.quote import Quote, QuoteStatus, QuoteVersion
from kapataz.domain.catalog.concepts import DismissedSuggestion
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.settings.professional import Professional


class TenantNotSetError(RuntimeError):
    """Se usó un repositorio de negocio sin fijar la cuenta en la transacción."""


class TenantMismatchError(RuntimeError):
    """Se intentó escribir una entidad de otra cuenta. Es un error de programación."""


@dataclass(frozen=True, slots=True)
class SeriesCounter:
    """Contador de una serie en un año (RN-F-01): último número y su fecha de expedición.

    ``last_number`` es None mientras no se ha emitido ninguna factura de la
    serie en ese año.
    """

    series: Series
    year: int
    last_number: DocumentNumber | None
    last_issue_date: date | None


class ProfessionalRepository(Protocol):
    @property
    def former(self) -> FormerDataRepository[TenantId]:
        """Lo que tenía antes de cambiarlo, para el diccionario de seudónimos (S10-54)."""
        ...

    async def get(self) -> Professional | None:
        """Datos del profesional de la cuenta, o None si aún no los ha dado."""
        ...

    async def save(self, professional: Professional) -> Professional:
        """Crea o sustituye la única fila de la cuenta y la devuelve con su ``lock_version``.

        Bloqueo optimista: si otro la guardó después de leer
        ``professional.lock_version``, lanza ``DataModifiedError``.
        """
        ...


class CustomerRepository(Protocol):
    @property
    def former(self) -> FormerDataRepository[CustomerId]:
        """Lo que tenían antes de corregirlos, para el diccionario de seudónimos (S10-54)."""
        ...

    async def add(self, customer: Customer) -> None:
        """Lanza ``DuplicateCustomerTaxIdError`` si el NIF ya está en la cuenta."""
        ...

    async def get(self, customer_id: CustomerId) -> Customer | None: ...

    async def save(self, customer: Customer) -> Customer:
        """Guarda nombre, NIF y domicilio, y lo devuelve con su ``lock_version`` nuevo.

        Lanza ``DuplicateCustomerTaxIdError`` si el NIF es de otro cliente y
        ``DataModifiedError`` si alguien lo guardó después de leer
        ``customer.lock_version``.
        """
        ...

    async def get_by_tax_id(self, tax_id: TaxId) -> Customer | None:
        """El cliente de la cuenta con ese NIF (RF-IN-08): el NIF es único por cuenta."""
        ...

    async def find_similar_by_name(
        self, name: str, *, min_similarity: float, limit: int
    ) -> tuple[Customer, ...]:
        """Candidatos a fusión por similitud de nombre, del más parecido al menos (RF-IN-08).

        La similitud va de 0 a 1 (trigramas del nombre sin acentos ni
        mayúsculas). Solo propone: la fusión la confirma el usuario.
        """
        ...

    async def list_all(self, *, limit: int) -> tuple[Customer, ...]:
        """Los clientes de la cuenta, del más antiguo al más nuevo, como mucho ``limit``.

        Es el diccionario de la seudonimización (capa 1 de ADR-030).
        """
        ...

    async def search(self, text: str | None, *, limit: int) -> tuple[Customer, ...]:
        """Clientes cuyo nombre contiene ``text``, sin acentos ni mayúsculas, por nombre.

        Sin ``text``, los primeros por nombre. Es el buscador del formulario
        (``docs/07`` §5.1), no la deduplicación de la ingesta.
        """
        ...


class CatalogRepository(Protocol):
    async def add(self, item: CatalogItem) -> None: ...

    async def get(self, item_id: CatalogItemId) -> CatalogItem | None: ...

    async def save(self, item: CatalogItem) -> None:
        """Guarda los cambios de un concepto (texto, unidad, precio, material y archivo)."""
        ...

    async def list_items(
        self, *, archived: bool, search: str | None, limit: int
    ) -> tuple[CatalogItem, ...]:
        """Activos o archivados, por orden alfabético del concepto (``docs/07`` §9.1)."""
        ...

    async def active_with_concept(self, concept: str) -> tuple[CatalogItem, ...]:
        """Los activos con ese concepto, sin distinguir mayúsculas (``docs/07`` §9.2)."""
        ...

    async def dismiss_suggestion(
        self, tenant_id: TenantId, suggestion: DismissedSuggestion, *, at: datetime
    ) -> None:
        """Recuerda que no se quiere esa sugerencia. Repetirlo no cambia nada (``docs/07`` §9.4)."""
        ...

    async def dismissed_suggestions(self, *, limit: int) -> tuple[DismissedSuggestion, ...]:
        """Las descartadas, de la más reciente a la más antigua."""
        ...


@dataclass(frozen=True, slots=True)
class QuoteCursor:
    """Posición en el listado de presupuestos: el último de la página anterior."""

    created_at: datetime
    id: QuoteId


@dataclass(frozen=True, slots=True)
class QuoteListItem:
    """Un presupuesto del listado, entero, con el nombre de su cliente para enseñarlo."""

    quote: Quote
    customer_name: str


# Longitud máxima de la búsqueda del listado (número, cliente o asunto).
MAX_QUOTE_SEARCH_LENGTH: Final = 100


class QuoteRepository(Protocol):
    async def add(self, quote: Quote) -> None: ...

    async def get(self, quote_id: QuoteId) -> Quote | None:
        """El presupuesto con sus versiones y líneas, leído de una sola vez."""
        ...

    async def get_for_update(self, quote_id: QuoteId) -> Quote | None:
        """Como ``get``, bloqueando la fila hasta el final de la transacción.

        La usa quien prepara una factura del presupuesto, la emite o borra su
        borrador: los tres miran las demás facturas antes de decidir.
        """
        ...

    async def quote_id_of(self, version_id: QuoteVersionId) -> QuoteId | None:
        """De qué presupuesto es una versión."""
        ...

    async def next_number(self, series: Series, year: int) -> DocumentNumber:
        """El número siguiente de la serie y el año en la cuenta (ADR-034).

        ``MAX(number) + 1`` con un bloqueo consultivo de la transacción sobre la
        cuenta, la serie y el año: dos altas a la vez reciben números
        distintos y seguidos. Convive con los números ya cargados
        (``seed_demo``), porque parte del máximo que hay.
        """
        ...

    async def list_page(
        self,
        *,
        statuses: Collection[QuoteStatus] | None,
        search: str | None,
        after: QuoteCursor | None,
        limit: int,
    ) -> tuple[QuoteListItem, ...]:
        """Presupuestos del más reciente al más antiguo, detrás de ``after``.

        ``search`` busca en el número, el nombre del cliente y el asunto de la
        versión actual, sin acentos ni mayúsculas.
        """
        ...

    async def count_by_status(self, *, search: str | None) -> Mapping[QuoteStatus, int]:
        """Cuántos hay de cada estado con esa búsqueda (los estados sin ninguno no salen)."""
        ...

    async def numbers_of(self, quote_ids: Collection[QuoteId]) -> Mapping[QuoteId, DocumentNumber]:
        """El número de los presupuestos de la cuenta con esos ids; los demás no salen."""
        ...

    async def expirable(self, today: date) -> tuple[QuoteId, ...]:
        """Enviados cuya validez ya pasó el día ``today`` (en España): los que caduca la tarea."""
        ...

    async def get_version(self, version_id: QuoteVersionId) -> QuoteVersion | None:
        """Una versión con sus líneas, sin el resto del presupuesto.

        La emisión de una factura que sale de un presupuesto la usa para copiar
        el tipo de destinatario y la vivienda (RN-F-13).
        """
        ...

    async def save(self, quote: Quote) -> Quote:
        """Guarda el estado y las versiones nuevas, la sustituida o la descartada.

        Las versiones enviadas no cambian (``KZQ02``): solo la de un borrador se
        reescribe (``Quote.revise``), se envía o se descarta. Bloqueo optimista
        (ADR-034): si otro lo guardó después de leer ``quote.lock_version``,
        lanza ``QuoteModifiedError``. Devuelve el presupuesto con su
        ``lock_version`` nuevo.
        """
        ...


class InvoiceRepository(Protocol):
    async def add_draft(self, invoice: Invoice) -> None:
        """Una factura nace como borrador (RF-FA-02): solo admite borradores."""
        ...

    async def has_issued(self) -> bool:
        """Si la cuenta ha emitido alguna factura: con ellas, el NIF no cambia (``docs/08`` §4)."""
        ...

    async def issued_ids(self) -> frozenset[InvoiceId]:
        """Las facturas que la cuenta tiene por emitidas, sin leerlas (verificador de la cadena)."""
        ...

    async def get(self, invoice_id: InvoiceId) -> Invoice | None:
        """Borrador o emitida, con sus líneas y, si es rectificativa, lo que rectifica."""
        ...

    async def get_for_update(self, invoice_id: InvoiceId) -> Invoice | None:
        """Como ``get``, bloqueando la fila hasta el final de la transacción.

        La emisión la usa para que nadie cambie las líneas del borrador mientras
        se numera y para que dos emisiones del mismo borrador no lo numeren dos
        veces.
        """
        ...

    async def list_for_quote(self, quote_id: QuoteId) -> tuple[Invoice, ...]:
        """Facturas, rectificativas y borradores que citan el presupuesto, por antigüedad."""
        ...

    async def list_group(self, invoice_ids: Collection[InvoiceId]) -> tuple[Invoice, ...]:
        """Las emitidas que comparten saldo con esas, incluidas, por antigüedad (ADR-037).

        Son las unidas por rectificativas emitidas, en cualquier sentido.
        """
        ...

    async def corrective_draft(self, invoice_ids: Collection[InvoiceId]) -> InvoiceId | None:
        """El borrador de rectificativa que corrige alguna de esas facturas, si lo hay."""
        ...

    async def last_business_withholding(self) -> Percentage | None:
        """La retención de la última factura emitida a una empresa, si la llevaba.

        Sin rectificativas. El editor la ofrece sin aplicarla (``docs/08`` §8.2).
        """
        ...

    async def save_draft(self, invoice: Invoice) -> Invoice:
        """Sustituye un borrador. Una factura emitida no se toca (RN-F-02).

        Bloqueo optimista: si otro lo guardó después de leer
        ``invoice.lock_version``, lanza ``InvoiceModifiedError``. Devuelve la
        factura con su ``lock_version`` nuevo.
        """
        ...

    async def delete_draft(self, invoice_id: InvoiceId) -> None:
        """Borra un borrador. Una emitida no se borra: se rectifica (RN-F-02)."""
        ...

    async def mark_issued(self, invoice: Invoice) -> None:
        """Pasa a emitida un borrador guardado: número, fechas, partes e importes."""
        ...


class PaymentRepository(Protocol):
    """Movimientos de las facturas: solo se añaden y, si están mal, se anulan (ADR-037)."""

    async def add(self, payment: Payment) -> None: ...

    async def list_for(self, invoice_ids: Collection[InvoiceId]) -> tuple[Payment, ...]:
        """Cobros y devoluciones de esas facturas, también los anulados, por fecha."""
        ...

    async def void(self, payment_id: PaymentId, user_id: UserId, at: datetime) -> None:
        """Anula un movimiento de la cuenta. Quien llama comprueba que se puede."""
        ...


class SeriesCounterRepository(Protocol):
    async def lock(self, series: Series, year: int) -> SeriesCounter:
        """Bloquea el contador de la serie y el año, y lo crea si no existe (RN-F-01).

        Lo crea sin carreras: dos emisiones simultáneas no crean dos contadores.
        Se llama después de bloquear la cabeza de la cadena (RN-F-07).
        """
        ...

    async def get(self, series: Series, year: int) -> SeriesCounter:
        """El contador tal como está, sin bloquearlo ni crearlo: para enseñarlo."""
        ...

    async def last_issue_date(self, series: Series) -> date | None:
        """Fecha de la última factura emitida de la serie, de cualquier año (RN-F-04).

        Solo es fiable con la cabeza de la cadena bloqueada, que impide
        cualquier otra emisión de la cuenta mientras tanto.
        """
        ...

    async def save(self, counter: SeriesCounter) -> None:
        """Guarda el contador bloqueado con ``lock`` en la misma transacción."""
        ...


class BillingChainRepository(Protocol):
    """La cadena única de registros de facturación de la cuenta (RN-F-07)."""

    async def lock_head(self) -> BillingRecord | None:
        """Bloquea la cabeza de la cadena y devuelve el último registro (None si está vacía).

        Crea la cabeza si no existe, sin carreras. Toda operación que añade un
        registro la llama antes que nada más y antes de bloquear el contador.
        """
        ...

    async def append(self, record: BillingRecord) -> None:
        """Añade el registro detrás del último y mueve la cabeza a él.

        Exige la cabeza bloqueada con ``lock_head`` en la misma transacción.
        Guarda el contenido canónico y la huella tal como vienen del dominio.
        """
        ...

    async def list_chain(self) -> tuple[BillingRecord, ...]:
        """La cadena completa de la cuenta, del primer registro al último."""
        ...

    async def stored(self) -> StoredChain:
        """La cabeza y todos los registros de la cuenta tal como están guardados.

        No construye ningún ``BillingRecord``, que no admite un registro
        alterado: es lo que lee el verificador de la cadena (ADR-012).
        """
        ...
