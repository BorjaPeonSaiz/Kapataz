"""Lo común a los casos de uso de lectura: periodos, agrupación, importes netos y límites.

**Periodos (RF-CO-05).** El modelo puede pasar fechas o un periodo con
nombre («este trimestre», «el mes pasado»). El nombre se resuelve aquí con la
fecha de hoy en la hora de España, que sale del ``Clock`` (ADR-001), nunca de
la hora del sistema. Los periodos son naturales y completos: «este año» va
del 1 de enero al 31 de diciembre (lo que aún no ha pasado no tiene
facturas). El resultado devuelve siempre el periodo resuelto, para que la
interfaz y la traza enseñen las fechas exactas.

**Importes netos (ADR-017).** Lo que suma una factura a lo facturado:

- emitida ordinaria o histórica: su base y su cuota;
- rectificativa por diferencias: su base y su cuota, que ya son la
  diferencia;
- rectificativa por sustitución: su base y su cuota menos lo que sustituye.

La rectificativa cuenta en la fecha y el cliente de la rectificativa: es el
documento que lo cambia.

**Tope de lo que se suma (S6-14).** ``total_facturado`` y
``ranking_clientes`` suman todos los documentos del periodo: una suma con
una parte de ellos sería una cifra falsa (RN-02). Por eso no se trunca: si el
periodo tiene más de ``MAX_SUMMED_DOCUMENTS``, lanza ``TooManyDocumentsError``
y la herramienta le dice al modelo que acote el periodo o el cliente.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from typing import Final, Self

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.billing_queries import (
    QUERY_TIMEZONE,
    DateRange,
    InvoicedDocument,
)
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

__all__ = [
    "MAX_SUMMED_DOCUMENTS",
    "QUERY_TIMEZONE",
    "CustomerNotFoundError",
    "InvoicedAmounts",
    "InvoicedGrouping",
    "PeriodSpec",
    "RelativePeriod",
    "TooManyDocumentsError",
    "add_up",
    "bucket_of",
    "check_limit",
    "invoiced_to_add_up",
    "net_amounts",
    "require_customer",
    "resolve_period",
    "today_in",
]


# Documentos que se suman como mucho en una consulta. Un autónomo de oficio
# emite del orden de cientos de facturas al año: caben varios años enteros, y la
# memoria y el tiempo de la consulta siguen acotados (S6-14).
MAX_SUMMED_DOCUMENTS: Final = 5000


class TooManyDocumentsError(ApplicationError):
    """El periodo tiene más documentos de los que se suman de una vez: hay que acotarlo."""

    slug = "consulta-demasiado-amplia"


class RelativePeriod(StrEnum):
    """Periodo con nombre. El valor es el que ve el modelo y el que va a la traza.

    ASCII y en minúsculas, para que la traza lo guarde (``TRACEABLE_STRING``):
    por eso «anio» y no «año».
    """

    THIS_MONTH = "este_mes"
    LAST_MONTH = "mes_pasado"
    THIS_QUARTER = "este_trimestre"
    LAST_QUARTER = "trimestre_pasado"
    THIS_YEAR = "este_anio"
    LAST_YEAR = "anio_pasado"


type PeriodSpec = DateRange | RelativePeriod


class InvoicedGrouping(StrEnum):
    """Cómo se reparte lo facturado (``agrupar_por``). Valores trazables, como los periodos."""

    CUSTOMER = "cliente"
    MONTH = "mes"
    QUARTER = "trimestre"
    YEAR = "anio"


def today_in(clock: Clock) -> date:
    """La fecha de hoy en España según el ``Clock``."""
    return clock.now().astimezone(QUERY_TIMEZONE).date()


def resolve_period(period: PeriodSpec, today: date) -> DateRange:
    """Las fechas de un periodo: las dadas o las del periodo con nombre respecto a ``today``."""
    if isinstance(period, DateRange):
        return period
    last_month = today.replace(day=1) - timedelta(days=1)
    quarter = _quarter_of(today)
    resolved = {
        RelativePeriod.THIS_MONTH: lambda: _month(today.year, today.month),
        RelativePeriod.LAST_MONTH: lambda: _month(last_month.year, last_month.month),
        RelativePeriod.THIS_QUARTER: lambda: _quarter(today.year, quarter),
        RelativePeriod.LAST_QUARTER: lambda: (
            _quarter(today.year, quarter - 1) if quarter > 1 else _quarter(today.year - 1, 4)
        ),
        RelativePeriod.THIS_YEAR: lambda: _year(today.year),
        RelativePeriod.LAST_YEAR: lambda: _year(today.year - 1),
    }
    return resolved[period]()


def bucket_of(day: date, grouping: InvoicedGrouping) -> DateRange:
    """El mes, el trimestre o el año natural de ``day``. Por cliente no hay periodo."""
    match grouping:
        case InvoicedGrouping.MONTH:
            return _month(day.year, day.month)
        case InvoicedGrouping.QUARTER:
            return _quarter(day.year, _quarter_of(day))
        case InvoicedGrouping.YEAR:
            return _year(day.year)
        case InvoicedGrouping.CUSTOMER:
            msg = "Agrupar por cliente no reparte por fechas."
            raise ValueError(msg)


def _quarter_of(day: date) -> int:
    return (day.month - 1) // 3 + 1


def _month(year: int, month: int) -> DateRange:
    following = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)  # noqa: PLR2004
    return DateRange(date(year, month, 1), following - timedelta(days=1))


def _quarter(year: int, quarter: int) -> DateRange:
    first_month = 3 * (quarter - 1) + 1
    return DateRange(_month(year, first_month).start, _month(year, first_month + 2).end)


def _year(year: int) -> DateRange:
    return DateRange(date(year, 1, 1), date(year, 12, 31))


@dataclass(frozen=True, slots=True)
class InvoicedAmounts:
    """Base, cuota y total (base + cuota) facturados, y de cuántos documentos salen."""

    base: Money
    tax: Money
    document_count: int

    @property
    def total(self) -> Money:
        return self.base + self.tax

    @classmethod
    def zero(cls) -> Self:
        return cls(Money.zero(), Money.zero(), 0)


def net_amounts(document: InvoicedDocument) -> tuple[Money, Money]:
    """Base y cuota que aporta una factura a lo facturado (ver el docstring del módulo)."""
    base, tax = document.base, document.tax
    if document.rectified_base is not None:
        base = base - document.rectified_base
    if document.rectified_tax is not None:
        tax = tax - document.rectified_tax
    return base, tax


def add_up(documents: Iterable[InvoicedDocument]) -> InvoicedAmounts:
    """Suma neta de unas facturas."""
    nets = [net_amounts(document) for document in documents]
    return InvoicedAmounts(
        sum_money(base for base, _ in nets), sum_money(tax for _, tax in nets), len(nets)
    )


def check_limit(limit: int, maximum: int) -> None:
    if not 1 <= limit <= maximum:
        msg = f"Se piden de 1 a {maximum} resultados."
        raise ValueError(msg)


async def invoiced_to_add_up(
    uow: UnitOfWork, period: DateRange, customer_id: CustomerId | None
) -> tuple[InvoicedDocument, ...]:
    """Todos los documentos facturados del periodo, o ``TooManyDocumentsError`` si no caben."""
    documents = await uow.billing_queries.invoiced_documents(
        period=period, customer_id=customer_id, limit=MAX_SUMMED_DOCUMENTS + 1
    )
    if len(documents) > MAX_SUMMED_DOCUMENTS:
        msg = f"El periodo tiene más de {MAX_SUMMED_DOCUMENTS} documentos."
        raise TooManyDocumentsError(msg)
    return documents


async def require_customer(uow: UnitOfWork, customer_id: CustomerId | None) -> None:
    """Un cliente que no está en la cuenta, o que es de otra, no existe (RN-10)."""
    if customer_id is not None and await uow.customers.get(customer_id) is None:
        raise CustomerNotFoundError("El cliente no existe.")
