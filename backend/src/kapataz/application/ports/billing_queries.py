"""BillingQueries: consultas de lectura sobre lo facturado, emitido e importado (ADR-017, RF-CO-04).

Es el único módulo que une las dos fuentes de facturas (ADR-017, «un solo
módulo de agregación»):

- **emitidas por la app** (``invoices``): solo las emitidas, nunca un
  borrador. Las rectificativas restan: la de diferencias ya trae su base en
  negativo, y la de sustitución trae lo rectificado (``rectified_base`` y
  ``rectified_tax``) para que se reste con la regla del dominio
  (``domain.billing.invoiced``);
- **histórico importado** (``historical_invoices`` y ``historical_quotes``):
  solo el de documentos aprobados (RN-08). Excluir un documento borra su
  histórico en la misma transacción, así que deja de contar en el acto.

Cada fila lleva su origen y el enlace que se cita (``SourceRef``, RF-CO-03).

- **Cuenta:** la fijada en la unidad de trabajo (``UnitOfWork.set_tenant``,
  ADR-024). El código filtra por ella y RLS lo vuelve a hacer. Un cliente de
  otra cuenta se comporta como uno que no existe: no devuelve nada.
- **Solo datos, sin reglas:** el puerto devuelve hechos (importes guardados,
  cobros sumados, muestras de precio). Las reglas del dinero (lo neto de una
  rectificativa, lo cobrable, lo pendiente) son del dominio
  (``domain.billing.invoiced``, ``calculation`` y ``payment``); qué se agrupa
  o se descarta lo decide la aplicación (``application/use_cases/queries``).
  Lo que el adaptador filtra en SQL por rendimiento repite una regla del
  dominio, y una prueba de integración compara los dos sobre los mismos datos
  (``tests/integration/queries/test_reglas_del_dominio_en_sql.py``).
- **Dinero en ``Money``** (Decimal, ADR-009). Ningún importe sale como float.
- **Sin datos personales en ``repr``:** el nombre del cliente y todo texto que
  venga de un documento (número impreso, concepto, unidad) va con
  ``repr=False``.
- **Acotadas** (S6-14): cada consulta devuelve como mucho ``limit`` filas y
  corre con un tiempo máximo en la base de datos. Si se agota, lanza
  ``BillingQueryTimeoutError``: nunca devuelve un resultado a medias.
"""

__all__ = [
    "MAX_CUSTOMER_SEARCH_LENGTH",
    "BillingQueries",
    "BillingQueryTimeoutError",
    "CustomerMatch",
    "DateRange",
    "InvoiceSource",
    "InvoiceSummary",
    "InvoicedDocument",
    "PriceSample",
    "QuoteSummary",
    "SourceKind",
    "SourceRef",
    "UnpaidInvoice",
]

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final, Protocol
from uuid import UUID

from kapataz.application.errors import ApplicationError
from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.ids import QuoteVersionId
from kapataz.domain.billing.invoiced import NetInvoiced, net_invoiced
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId

# Texto con el que se busca un cliente o el concepto de un precio: lo escribe
# el usuario o el modelo, y nunca necesita más.
MAX_CUSTOMER_SEARCH_LENGTH: Final = 120


class BillingQueryTimeoutError(ApplicationError):
    """La consulta ha pasado de su tiempo máximo en la base de datos (S6-14).

    No lleva nada de la consulta: solo que no ha terminado a tiempo.
    """

    slug = "consulta-sin-tiempo"


class InvoiceSource(StrEnum):
    """De dónde sale una factura. El valor es el que ve el modelo."""

    ISSUED = "emitida"
    HISTORICAL = "historico"


class SourceKind(StrEnum):
    """Qué se cita (RF-CO-03). El valor es el que ve el modelo y la interfaz."""

    # ``SourceRef.id`` es ``invoices.id``.
    ISSUED_INVOICE = "factura_emitida"
    # ``SourceRef.id`` es ``quotes.id``.
    QUOTE = "presupuesto"
    # ``SourceRef.id`` es el documento importado (``source_documents.id``): lo
    # que se abre al citarlo es el PDF original, no la fila del histórico.
    HISTORICAL_INVOICE = "factura_historica"
    HISTORICAL_QUOTE = "presupuesto_historico"

    @property
    def source(self) -> InvoiceSource:
        historical = self in {SourceKind.HISTORICAL_INVOICE, SourceKind.HISTORICAL_QUOTE}
        return InvoiceSource.HISTORICAL if historical else InvoiceSource.ISSUED


@dataclass(frozen=True, slots=True)
class DateRange:
    """Periodo de fechas con los dos extremos incluidos."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            msg = "El periodo empieza después de terminar."
            raise ValueError(msg)

    def __contains__(self, day: object) -> bool:
        return isinstance(day, date) and self.start <= day <= self.end


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceRef:
    """Enlace citable a un documento (RF-CO-03).

    ``number`` es el número tal como consta: el de la serie de la app
    («F-2026-0001») o el impreso en el documento importado, que es texto del
    PDF y no se muestra en ``repr``.
    """

    kind: SourceKind
    id: UUID
    number: str = field(repr=False)
    issue_date: date


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoicedDocument:
    """Lo que una factura aporta a lo facturado: importes guardados, sin restar nada.

    - Emitida ordinaria: su base y su cuota.
    - Rectificativa por diferencias: su base y su cuota, que ya son la
      diferencia (pueden ser negativas); ``correction_type`` lo dice.
    - Rectificativa por sustitución: su base y su cuota (el contenido
      correcto) y, en ``rectified_base`` y ``rectified_tax``, la suma de lo
      que sustituye (``CorrectiveInvoice.rectified_totals``), que ``net``
      resta.
    - Histórica: la suma de su desglose de IVA impreso (ADR-017, «Traducción
      del total impreso»).

    Lo rectificado va siempre en pareja y solo en la de sustitución: con una
    sola mitad, o en otra clase de factura, la resta daría una cifra falsa.
    """

    ref: SourceRef
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    base: Money
    tax: Money
    correction_type: CorrectionType | None = None
    rectified_base: Money | None = None
    rectified_tax: Money | None = None

    def __post_init__(self) -> None:
        substitution = self.correction_type is CorrectionType.SUBSTITUTION
        if (self.rectified_base is None) != (self.rectified_tax is None):
            msg = "La base y la cuota rectificadas van juntas."
            raise ValueError(msg)
        if (self.rectified_base is not None) != substitution:
            msg = "Solo la rectificativa por sustitución, y siempre, trae lo rectificado."
            raise ValueError(msg)

    @property
    def rectified(self) -> tuple[Money, Money] | None:
        """Lo que sustituye, como par (``RectifiedInvoice.rectified_amount``)."""
        match self.rectified_base, self.rectified_tax:
            case Money() as base, Money() as tax:
                return base, tax
            case _:
                return None

    @property
    def net(self) -> NetInvoiced:
        """Lo que aporta a lo facturado, con la regla del dominio (ADR-017)."""
        return net_invoiced(self.base, self.tax, self.rectified)


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerMatch:
    """Un cliente cuyo nombre contiene el texto buscado o se le parece."""

    id: CustomerId
    name: str = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class PriceSample:
    """Una línea facturada de un concepto: una muestra del precio habitual (RN-07).

    Sale de una factura emitida ordinaria (nunca de una rectificativa ni de las
    líneas que restan fases anteriores) o del histórico aprobado. El precio es
    el unitario guardado, antes del descuento de la línea. ``unit`` falta si
    la línea no la lleva, como en las emitidas antes de la migración 0021.
    """

    ref: SourceRef
    description: str = field(repr=False)
    unit_price: Money
    quantity: Quantity | None
    unit: str | None = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceSummary:
    """Una factura en un listado: emitida o histórica, con sus importes guardados."""

    ref: SourceRef
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    base: Money
    tax: Money
    # Solo las emitidas: si es rectificativa, de qué clase. El histórico no la sabe.
    correction_type: CorrectionType | None = None
    due_date: date | None = None

    @property
    def total(self) -> Money:
        """Base más cuota: el importe total de la factura (ImporteTotal de la AEAT)."""
        return self.base + self.tax


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteSummary:
    """Un presupuesto en un listado: de la app o del histórico.

    Los de la app no guardan su base: la calcula el dominio desde las líneas
    de la versión vigente (``current_version_id``, RN-02). Los del histórico
    traen la suma de su desglose impreso y no tienen estado.
    """

    ref: SourceRef
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    status: QuoteStatus | None
    current_version_id: QuoteVersionId | None
    historical_base: Money | None
    valid_until: date | None


@dataclass(frozen=True, slots=True, kw_only=True)
class UnpaidInvoice:
    """Una factura emitida con cobros por debajo de lo cobrable (RF-FA-06).

    ``collectible`` es el total menos la retención de IRPF (incluye la
    garantía, que se cobra al vencer): el adaptador lo calcula con
    ``calculation.collectible_amount`` sobre los importes guardados, la misma
    regla que ``InvoiceTotals.collectible``. ``paid`` es la suma de sus
    cobros. ``substituted`` dice si una rectificativa emitida por sustitución
    la reemplaza, y ``corrected_by_difference``, si alguna por diferencias la
    corrige.
    """

    ref: SourceRef
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    collectible: Money
    paid: Money
    due_date: date | None
    substituted: bool
    corrected_by_difference: bool


class BillingQueries(Protocol):
    """Consultas de lectura de la cuenta fijada en la unidad de trabajo."""

    async def search_customers(self, text: str, *, limit: int) -> tuple[CustomerMatch, ...]:
        """Clientes cuyo nombre contiene ``text`` o se le parece, del más parecido al menos.

        Sin acentos ni mayúsculas. ``text`` es texto libre (del modelo): se
        busca como literal, sin comodines.
        """
        ...

    async def invoiced_documents(
        self, *, period: DateRange, customer_id: CustomerId | None, limit: int
    ) -> tuple[InvoicedDocument, ...]:
        """Las facturas emitidas y las históricas aprobadas con fecha de emisión en el periodo.

        Del más reciente al más antiguo (fecha y número), como mucho
        ``limit``. Quien suma pide uno más de los que admite: si llegan
        todos, el periodo tiene más documentos de los que se pueden sumar.
        """
        ...

    async def price_samples(
        self, concept: str, *, since: date | None = None, limit: int
    ) -> tuple[PriceSample, ...]:
        """Líneas facturadas cuyo concepto tiene todas las palabras de ``concept``.

        Búsqueda de texto en español sin acentos (``kapataz_es``), de la más
        reciente a la más antigua, como mucho ``limit``. Sin palabras con
        significado (solo «de», «la»…), no devuelve nada. Con ``since``, solo
        las de documentos con fecha de ese día en adelante (la ventana de P2,
        ADR-023): la aplicación vuelve a filtrar con la regla del dominio.
        """
        ...

    async def priced_lines(self, *, since: date, limit: int) -> tuple[PriceSample, ...]:
        """Todas las líneas que serían muestra de precio, de ``since`` en adelante.

        Las mismas fuentes y reglas que ``price_samples``, sin buscar ningún
        concepto: de ellas salen los conceptos frecuentes que se sugieren para
        el catálogo (D9). De la más reciente a la más antigua, como mucho
        ``limit``.
        """
        ...

    async def list_invoices(
        self,
        *,
        period: DateRange | None,
        customer_id: CustomerId | None,
        source: InvoiceSource | None,
        limit: int,
    ) -> tuple[InvoiceSummary, ...]:
        """Facturas emitidas y del histórico aprobado, de la más reciente a la más antigua."""
        ...

    async def list_quotes(
        self,
        *,
        period: DateRange | None,
        customer_id: CustomerId | None,
        statuses: frozenset[QuoteStatus] | None,
        include_historical: bool,
        limit: int,
    ) -> tuple[QuoteSummary, ...]:
        """Presupuestos de la app y del histórico aprobado, del más reciente al más antiguo.

        La fecha de un presupuesto de la app es la de su último envío en la
        hora de España (ADR-034) o, si no se ha enviado nunca, la de su alta;
        la de uno histórico, la impresa. ``statuses`` solo filtra
        los de la app.
        """
        ...

    async def unpaid_invoices(
        self, *, customer_id: CustomerId | None, limit: int
    ) -> tuple[UnpaidInvoice, ...]:
        """Facturas emitidas cuyos cobros no llegan a lo cobrable, por vencimiento.

        Primero las que vencen antes (sin vencimiento, al final). El histórico
        no sabe de cobros y no sale.
        """
        ...

    async def printed_invoice_numbers(self, year: int) -> tuple[str, ...]:
        """Los números impresos de las facturas importadas de ese año, de la última a la primera.

        Para avisar de que la serie de la app choca con la de otro programa
        (D4 de la propuesta 02). Sin límite de filas: uno que faltara sería un
        choque que no se ve.
        """
        ...
