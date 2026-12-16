"""Adaptador PostgreSQL de ``BillingQueries``: el único que une emitidas e histórico (ADR-017).

Solo lee. Cada consulta filtra por la cuenta fijada en la unidad de trabajo y
RLS lo vuelve a hacer (ADR-024). Del histórico solo cuenta el de documentos
aprobados (RN-08): se une con ``source_documents`` en estado ``approved``,
aunque excluir un documento ya borra su histórico en la misma transacción.

Índices (migración 0018; EXPLAIN en ``docs/02-arquitectura.md``, puertos):

- fechas de emisión: ``ix_invoices_tenant_id_issue_date``,
  ``ix_historical_invoices_tenant_id_issue_date``,
  ``ix_historical_quotes_tenant_id_issue_date`` y
  ``ix_quotes_tenant_id_created_at``;
- concepto de las líneas, en español sin acentos (``public.kapataz_es``):
  ``ix_invoice_lines_description_search`` e
  ``ix_historical_lines_description_search``;
- lo demás va por las claves compuestas que ya existen (cobros por factura,
  rectificaciones por factura, desglose de IVA por documento y clientes por
  trigramas).

Las dos fuentes se piden por separado, cada una con el límite, y se mezclan
aquí por fecha: una ``UNION`` con columnas distintas no ahorra nada.

Límites (S6-14, como S5-04 en la búsqueda): cada consulta fija en su
transacción ``statement_timeout`` (``STATEMENT_TIMEOUT``, con
``set_config(..., true)``, que es ``SET LOCAL``) y lleva ``LIMIT``. Las
herramientas del agente las lanzan con lo que pide el modelo: un periodo
de décadas o un concepto que casa con todo no deja una conexión ocupada.
Si el tiempo se agota, ``BillingQueryTimeoutError``, sin el texto de
PostgreSQL. La propuesta de precios consulta en la misma transacción en la
que se guarda el borrador, así que al terminar cada consulta se repone el
tiempo que había (``_bounded``): el límite no alcanza a ninguna escritura.
"""

from collections.abc import Callable, Coroutine, Iterable
from datetime import date, datetime, time, timedelta
from functools import wraps
from typing import Any, Concatenate, Final

import structlog
from sqlalchemy import (
    ColumnElement,
    Integer,
    String,
    and_,
    cast,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    true,
    type_coerce,
)
from sqlalchemy.engine import Result
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql import Executable

from kapataz.application.ports.billing_queries import (
    BillingQueryTimeoutError,
    CustomerMatch,
    DateRange,
    InvoicedDocument,
    InvoiceSource,
    InvoiceSummary,
    PriceSample,
    QuoteSummary,
    SourceKind,
    SourceRef,
    UnpaidInvoice,
)
from kapataz.domain.billing.calculation import collectible_amount
from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.ids import QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.spain_time import SPAIN_TIMEZONE, spain_date
from kapataz.infrastructure.persistence.money import cents_to_money
from kapataz.infrastructure.persistence.session_config import set_statement_timeout
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of
from kapataz.infrastructure.persistence.tables import (
    CustomerRow,
    HistoricalInvoiceRow,
    HistoricalLineRow,
    HistoricalQuoteRow,
    HistoricalVatRowRow,
    InvoiceCorrectionRow,
    InvoiceLineRow,
    InvoiceRow,
    PaymentRow,
    QuoteRow,
    QuoteVersionRow,
    SourceDocumentRow,
)
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

_log = structlog.get_logger(__name__)

# La misma configuración que la búsqueda (migración 0015) y que los índices de
# la 0018: si cambia aquí y no allí, PostgreSQL deja de usar el índice.
TEXT_SEARCH_CONFIG: Final = "public.kapataz_es"
# Similitud de trigramas mínima para proponer un cliente por nombre parecido.
CUSTOMER_SIMILARITY: Final = 0.3
# Tiempo máximo de cada sentencia, en la transacción (S6-14). Con los índices
# de la 0018, estas consultas tardan milisegundos; el mismo que la búsqueda.
STATEMENT_TIMEOUT: Final = "2s"
# SQLSTATE de una sentencia cancelada por ``statement_timeout``.
QUERY_CANCELED: Final = "57014"

_TIMEOUT = text("SELECT current_setting('statement_timeout')")

_REGCONFIG: ColumnElement[Any] = literal_column(f"'{TEXT_SEARCH_CONFIG}'::regconfig")
_ISSUED = "issued"
_APPROVED = "approved"


def description_vector(column: Any) -> ColumnElement[Any]:  # noqa: ANN401 - columna de SQLAlchemy
    """La expresión de los índices de concepto de la 0018, tal cual."""
    return func.to_tsvector(_REGCONFIG, column)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _issued_number(row: Any) -> str:  # noqa: ANN401 - fila de SQLAlchemy
    return str(DocumentNumber(Series(row.series), row.issue_year, row.number))


def _issued_ref(row: Any) -> SourceRef:  # noqa: ANN401
    return SourceRef(
        kind=SourceKind.ISSUED_INVOICE,
        id=row.id,
        number=_issued_number(row),
        issue_date=row.issue_date,
    )


def _historical_ref(kind: SourceKind, row: Any) -> SourceRef:  # noqa: ANN401
    return SourceRef(
        kind=kind, id=row.source_document_id, number=row.number, issue_date=row.issue_date
    )


def _money(value: Money | None) -> Money:
    return Money.zero() if value is None else value


def _recent_first[T](items: Iterable[T], ref: Any, limit: int) -> tuple[T, ...]:  # noqa: ANN401
    """Las de las dos fuentes, de la más reciente a la más antigua, como mucho ``limit``."""
    ordered = sorted(
        items,
        key=lambda item: (ref(item).issue_date, ref(item).kind.source, ref(item).number),
        reverse=True,
    )
    return tuple(ordered[:limit])


def _madrid_bounds(period: DateRange) -> tuple[datetime, datetime]:
    """El periodo como instantes: desde el primer día a las 0:00 hasta el siguiente al último."""
    start = datetime.combine(period.start, time.min, tzinfo=SPAIN_TIMEZONE)
    end = datetime.combine(period.end + timedelta(days=1), time.min, tzinfo=SPAIN_TIMEZONE)
    return start, end


def _bounded[**P, T](
    query: Callable[Concatenate["SqlBillingQueries", P], Coroutine[Any, Any, T]],
) -> Callable[Concatenate["SqlBillingQueries", P], Coroutine[Any, Any, T]]:
    """Fija el tiempo máximo de las sentencias de ``query`` y, al terminar, repone el de antes.

    Si ``query`` falla no se repone: tras un error de PostgreSQL la transacción
    ya no admite más sentencias, y al deshacerla se pierde el ``SET LOCAL``.
    """

    @wraps(query)
    async def bounded(self: "SqlBillingQueries", /, *args: P.args, **kwargs: P.kwargs) -> T:
        session = self._session
        previous = (await session.execute(_TIMEOUT)).scalar_one()
        await set_statement_timeout(session, STATEMENT_TIMEOUT)
        result = await query(self, *args, **kwargs)
        await set_statement_timeout(session, previous)
        return result

    return bounded


class SqlBillingQueries:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def _run(self, statement: Executable) -> Result[Any]:
        """Ejecuta ``statement``; si pasa de su tiempo, ``BillingQueryTimeoutError``."""
        try:
            return await self._session.execute(statement)
        except DBAPIError as error:
            if sqlstate_of(error) != QUERY_CANCELED:
                raise
            # Sin la consulta ni el texto de PostgreSQL: solo que no terminó.
            _log.warning("consulta_de_facturacion_sin_tiempo", limite=STATEMENT_TIMEOUT)
            msg = "La consulta no ha terminado a tiempo."
            raise BillingQueryTimeoutError(msg) from None

    # ------------------------------------------------------------- clientes

    @_bounded
    async def search_customers(self, text_: str, *, limit: int) -> tuple[CustomerMatch, ...]:
        tenant_id = self._scope.tenant_id
        # Umbral de la transacción para el operador % (usa ix_customers_name_trgm).
        await self._session.execute(
            text("SELECT set_config('pg_trgm.similarity_threshold', :threshold, true)"),
            {"threshold": str(CUSTOMER_SIMILARITY)},
        )
        key = func.customer_name_key(CustomerRow.name)
        wanted = func.customer_name_key(cast(text_, String))
        pattern = func.customer_name_key(cast(f"%{_escape_like(text_)}%", String))
        rows = await self._run(
            select(CustomerRow.id, CustomerRow.name)
            .where(
                CustomerRow.tenant_id == tenant_id,
                or_(key.like(pattern, escape="\\"), key.op("%")(wanted)),
            )
            .order_by(func.similarity(key, wanted).desc(), CustomerRow.name, CustomerRow.id)
            .limit(limit)
        )
        return tuple(CustomerMatch(id=CustomerId(row.id), name=row.name) for row in rows)

    # ------------------------------------------------------------ facturado

    @_bounded
    async def invoiced_documents(
        self, *, period: DateRange, customer_id: CustomerId | None, limit: int
    ) -> tuple[InvoicedDocument, ...]:
        issued = await self._issued_invoiced(period, customer_id, limit)
        historical = await self._historical_invoiced(period, customer_id, limit)
        return _recent_first([*issued, *historical], lambda d: d.ref, limit)

    async def _issued_invoiced(
        self, period: DateRange, customer_id: CustomerId | None, limit: int
    ) -> list[InvoicedDocument]:
        tenant_id = self._scope.tenant_id
        corrections = aliased(InvoiceCorrectionRow)
        by_corrective = and_(
            corrections.tenant_id == InvoiceRow.tenant_id,
            corrections.corrective_invoice_id == InvoiceRow.id,
        )
        # La suma de lo sustituido es ``CorrectiveInvoice.rectified_totals``
        # hecha en SQL: así no se lee cada rectificada de hasta 5000 documentos.
        # ``test_reglas_del_dominio_en_sql`` comprueba que coincide.
        rectified_base = (
            select(func.sum(corrections.rectified_base)).where(by_corrective).scalar_subquery()
        )
        rectified_tax = (
            select(func.sum(corrections.rectified_tax)).where(by_corrective).scalar_subquery()
        )
        query = (
            select(
                InvoiceRow.id,
                InvoiceRow.series,
                InvoiceRow.issue_year,
                InvoiceRow.number,
                InvoiceRow.issue_date,
                InvoiceRow.customer_id,
                CustomerRow.name.label("customer_name"),
                InvoiceRow.base_total,
                InvoiceRow.tax_total,
                InvoiceRow.correction_type,
                rectified_base.label("rectified_base"),
                rectified_tax.label("rectified_tax"),
            )
            .join(
                CustomerRow,
                and_(
                    CustomerRow.tenant_id == InvoiceRow.tenant_id,
                    CustomerRow.id == InvoiceRow.customer_id,
                ),
            )
            .where(
                InvoiceRow.tenant_id == tenant_id,
                InvoiceRow.status == _ISSUED,
                InvoiceRow.issue_date.between(period.start, period.end),
            )
            .order_by(
                InvoiceRow.issue_date.desc(), InvoiceRow.series.desc(), InvoiceRow.number.desc()
            )
            .limit(limit)
        )
        if customer_id is not None:
            query = query.where(InvoiceRow.customer_id == customer_id)
        documents = []
        for row in await self._run(query):
            correction = (
                None if row.correction_type is None else CorrectionType(row.correction_type)
            )
            substitution = correction is CorrectionType.SUBSTITUTION
            documents.append(
                InvoicedDocument(
                    ref=_issued_ref(row),
                    customer_id=CustomerId(row.customer_id),
                    customer_name=row.customer_name,
                    base=row.base_total,
                    tax=row.tax_total,
                    correction_type=correction,
                    rectified_base=_money(row.rectified_base) if substitution else None,
                    rectified_tax=_money(row.rectified_tax) if substitution else None,
                )
            )
        return documents

    async def _historical_invoiced(
        self, period: DateRange, customer_id: CustomerId | None, limit: int
    ) -> list[InvoicedDocument]:
        header = HistoricalInvoiceRow
        query = (
            self._historical_headers(
                header,
                period,
                customer_id,
                HistoricalVatRowRow.historical_invoice_id,
                header.due_date,
            )
            .order_by(header.issue_date.desc(), header.number.desc())
            .limit(limit)
        )
        return [
            InvoicedDocument(
                ref=_historical_ref(SourceKind.HISTORICAL_INVOICE, row),
                customer_id=CustomerId(row.customer_id),
                customer_name=row.customer_name,
                base=_money(row.base),
                tax=_money(row.tax),
            )
            for row in await self._run(query)
        ]

    def _historical_headers(
        self,
        header: type[HistoricalInvoiceRow] | type[HistoricalQuoteRow],
        period: DateRange | None,
        customer_id: CustomerId | None,
        vat_parent: Any,  # noqa: ANN401 - columna de SQLAlchemy
        extra: Any,  # noqa: ANN401 - vencimiento o validez
    ) -> Any:  # noqa: ANN401 - Select con columnas propias
        """Cabeceras del histórico aprobado con la suma de su desglose de IVA."""
        tenant_id = self._scope.tenant_id
        by_document = and_(
            HistoricalVatRowRow.tenant_id == header.tenant_id, vat_parent == header.id
        )
        query = (
            select(
                header.id,
                header.source_document_id,
                header.number,
                header.issue_date,
                header.customer_id,
                CustomerRow.name.label("customer_name"),
                select(func.sum(HistoricalVatRowRow.base))
                .where(by_document)
                .scalar_subquery()
                .label("base"),
                select(func.sum(HistoricalVatRowRow.tax))
                .where(by_document)
                .scalar_subquery()
                .label("tax"),
                extra,
            )
            .join(
                SourceDocumentRow,
                and_(
                    SourceDocumentRow.tenant_id == header.tenant_id,
                    SourceDocumentRow.id == header.source_document_id,
                    SourceDocumentRow.status == _APPROVED,
                ),
            )
            .join(
                CustomerRow,
                and_(
                    CustomerRow.tenant_id == header.tenant_id, CustomerRow.id == header.customer_id
                ),
            )
            .where(header.tenant_id == tenant_id)
        )
        if period is not None:
            query = query.where(header.issue_date.between(period.start, period.end))
        if customer_id is not None:
            query = query.where(header.customer_id == customer_id)
        return query

    # --------------------------------------------------------------- precios

    @_bounded
    async def price_samples(
        self, concept: str, *, since: date | None = None, limit: int
    ) -> tuple[PriceSample, ...]:
        query = func.plainto_tsquery(_REGCONFIG, concept)
        issued = await self._issued_samples(
            [
                func.numnode(query) > 0,
                description_vector(InvoiceLineRow.description).op("@@")(query),
            ],
            since,
            limit,
        )
        historical = await self._historical_samples(
            [
                func.numnode(query) > 0,
                description_vector(HistoricalLineRow.description).op("@@")(query),
            ],
            since,
            limit,
        )
        return _recent_first([*issued, *historical], lambda s: s.ref, limit)

    @_bounded
    async def priced_lines(self, *, since: date, limit: int) -> tuple[PriceSample, ...]:
        # Sin concepto: van por los índices de fecha de emisión de cada cabecera.
        issued = await self._issued_samples([], since, limit)
        historical = await self._historical_samples([], since, limit)
        return _recent_first([*issued, *historical], lambda s: s.ref, limit)

    async def _issued_samples(
        self, match: list[ColumnElement[bool]], since: date | None, limit: int
    ) -> list[PriceSample]:
        tenant_id = self._scope.tenant_id
        if since is not None:
            match = [*match, InvoiceRow.issue_date >= since]
        rows = await self._run(
            select(
                InvoiceRow.id,
                InvoiceRow.series,
                InvoiceRow.issue_year,
                InvoiceRow.number,
                InvoiceRow.issue_date,
                InvoiceLineRow.description,
                InvoiceLineRow.unit_price,
                InvoiceLineRow.quantity,
                InvoiceLineRow.unit,
            )
            .join(
                InvoiceRow,
                and_(
                    InvoiceRow.tenant_id == InvoiceLineRow.tenant_id,
                    InvoiceRow.id == InvoiceLineRow.invoice_id,
                ),
            )
            .where(
                InvoiceLineRow.tenant_id == tenant_id,
                *match,
                InvoiceRow.status == _ISSUED,
                # Ni rectificativas ni las líneas que restan fases anteriores:
                # no son precios de un trabajo.
                InvoiceRow.correction_type.is_(None),
                InvoiceLineRow.origin.is_distinct_from("prior_invoice"),
                type_coerce(InvoiceLineRow.unit_price, Integer) > 0,
            )
            .order_by(
                InvoiceRow.issue_date.desc(), InvoiceRow.number.desc(), InvoiceLineRow.position
            )
            .limit(limit)
        )
        return [
            PriceSample(
                ref=_issued_ref(row),
                description=row.description,
                unit_price=row.unit_price,
                quantity=Quantity(row.quantity),
                unit=row.unit,
            )
            for row in rows
        ]

    async def _historical_samples(
        self, match: list[ColumnElement[bool]], since: date | None, limit: int
    ) -> list[PriceSample]:
        tenant_id = self._scope.tenant_id
        header = HistoricalInvoiceRow
        if since is not None:
            match = [*match, header.issue_date >= since]
        rows = await self._run(
            select(
                header.source_document_id,
                header.number,
                header.issue_date,
                HistoricalLineRow.description,
                HistoricalLineRow.unit_price,
                HistoricalLineRow.quantity,
                HistoricalLineRow.unit,
            )
            .join(
                header,
                and_(
                    header.tenant_id == HistoricalLineRow.tenant_id,
                    header.id == HistoricalLineRow.historical_invoice_id,
                ),
            )
            .join(
                SourceDocumentRow,
                and_(
                    SourceDocumentRow.tenant_id == header.tenant_id,
                    SourceDocumentRow.id == header.source_document_id,
                    SourceDocumentRow.status == _APPROVED,
                ),
            )
            .where(
                HistoricalLineRow.tenant_id == tenant_id,
                *match,
                type_coerce(HistoricalLineRow.unit_price, Integer) > 0,
            )
            .order_by(header.issue_date.desc(), header.number.desc(), HistoricalLineRow.position)
            .limit(limit)
        )
        return [
            PriceSample(
                ref=_historical_ref(SourceKind.HISTORICAL_INVOICE, row),
                description=row.description,
                unit_price=row.unit_price,
                quantity=None if row.quantity is None else Quantity(row.quantity),
                unit=row.unit,
            )
            for row in rows
        ]

    # -------------------------------------------------------------- listados

    @_bounded
    async def list_invoices(
        self,
        *,
        period: DateRange | None,
        customer_id: CustomerId | None,
        source: InvoiceSource | None,
        limit: int,
    ) -> tuple[InvoiceSummary, ...]:
        items: list[InvoiceSummary] = []
        if source in {None, InvoiceSource.ISSUED}:
            items.extend(await self._issued_summaries(period, customer_id, limit))
        if source in {None, InvoiceSource.HISTORICAL}:
            query = self._historical_headers(
                HistoricalInvoiceRow,
                period,
                customer_id,
                HistoricalVatRowRow.historical_invoice_id,
                HistoricalInvoiceRow.due_date,
            ).order_by(HistoricalInvoiceRow.issue_date.desc(), HistoricalInvoiceRow.number.desc())
            items.extend(
                InvoiceSummary(
                    ref=_historical_ref(SourceKind.HISTORICAL_INVOICE, row),
                    customer_id=CustomerId(row.customer_id),
                    customer_name=row.customer_name,
                    base=_money(row.base),
                    tax=_money(row.tax),
                    due_date=row.due_date,
                )
                for row in await self._run(query.limit(limit))
            )
        return _recent_first(items, lambda item: item.ref, limit)

    async def _issued_summaries(
        self, period: DateRange | None, customer_id: CustomerId | None, limit: int
    ) -> list[InvoiceSummary]:
        query = (
            select(
                InvoiceRow.id,
                InvoiceRow.series,
                InvoiceRow.issue_year,
                InvoiceRow.number,
                InvoiceRow.issue_date,
                InvoiceRow.due_date,
                InvoiceRow.customer_id,
                CustomerRow.name.label("customer_name"),
                InvoiceRow.base_total,
                InvoiceRow.tax_total,
                InvoiceRow.correction_type,
            )
            .join(
                CustomerRow,
                and_(
                    CustomerRow.tenant_id == InvoiceRow.tenant_id,
                    CustomerRow.id == InvoiceRow.customer_id,
                ),
            )
            .where(InvoiceRow.tenant_id == self._scope.tenant_id, InvoiceRow.status == _ISSUED)
            .order_by(
                InvoiceRow.issue_date.desc(), InvoiceRow.series.desc(), InvoiceRow.number.desc()
            )
            .limit(limit)
        )
        if period is not None:
            query = query.where(InvoiceRow.issue_date.between(period.start, period.end))
        if customer_id is not None:
            query = query.where(InvoiceRow.customer_id == customer_id)
        return [
            InvoiceSummary(
                ref=_issued_ref(row),
                customer_id=CustomerId(row.customer_id),
                customer_name=row.customer_name,
                base=row.base_total,
                tax=row.tax_total,
                correction_type=None
                if row.correction_type is None
                else CorrectionType(row.correction_type),
                due_date=row.due_date,
            )
            for row in await self._run(query)
        ]

    @_bounded
    async def list_quotes(
        self,
        *,
        period: DateRange | None,
        customer_id: CustomerId | None,
        statuses: frozenset[QuoteStatus] | None,
        include_historical: bool,
        limit: int,
    ) -> tuple[QuoteSummary, ...]:
        items = await self._app_quotes(period, customer_id, statuses, limit)
        if include_historical:
            query = self._historical_headers(
                HistoricalQuoteRow,
                period,
                customer_id,
                HistoricalVatRowRow.historical_quote_id,
                HistoricalQuoteRow.valid_until,
            ).order_by(HistoricalQuoteRow.issue_date.desc(), HistoricalQuoteRow.number.desc())
            items.extend(
                QuoteSummary(
                    ref=_historical_ref(SourceKind.HISTORICAL_QUOTE, row),
                    customer_id=CustomerId(row.customer_id),
                    customer_name=row.customer_name,
                    status=None,
                    current_version_id=None,
                    historical_base=_money(row.base),
                    valid_until=row.valid_until,
                )
                for row in await self._run(query.limit(limit))
            )
        return _recent_first(items, lambda item: item.ref, limit)

    async def _app_quotes(
        self,
        period: DateRange | None,
        customer_id: CustomerId | None,
        statuses: frozenset[QuoteStatus] | None,
        limit: int,
    ) -> list[QuoteSummary]:
        # La versión vigente es la última (``Quote.current_version``).
        current = (
            select(QuoteVersionRow.id, QuoteVersionRow.valid_until)
            .where(
                QuoteVersionRow.tenant_id == QuoteRow.tenant_id,
                QuoteVersionRow.quote_id == QuoteRow.id,
            )
            .order_by(QuoteVersionRow.version.desc())
            .limit(1)
            .lateral("current_version")
        )
        # La fecha del presupuesto es la de su último envío (ADR-034); la de un
        # borrador que no se ha enviado nunca, la de su alta.
        last_sent = (
            select(func.max(QuoteVersionRow.sent_at))
            .where(
                QuoteVersionRow.tenant_id == QuoteRow.tenant_id,
                QuoteVersionRow.quote_id == QuoteRow.id,
            )
            .scalar_subquery()
        )
        dated_at = func.coalesce(last_sent, QuoteRow.created_at)
        query = (
            select(
                QuoteRow.id,
                QuoteRow.series,
                QuoteRow.year,
                QuoteRow.number,
                QuoteRow.status,
                dated_at.label("dated_at"),
                QuoteRow.customer_id,
                CustomerRow.name.label("customer_name"),
                current.c.id.label("version_id"),
                current.c.valid_until,
            )
            .join(
                CustomerRow,
                and_(
                    CustomerRow.tenant_id == QuoteRow.tenant_id,
                    CustomerRow.id == QuoteRow.customer_id,
                ),
            )
            .join(current, true())
            .where(QuoteRow.tenant_id == self._scope.tenant_id)
            .order_by(dated_at.desc(), QuoteRow.id)
            .limit(limit)
        )
        if period is not None:
            start, end = _madrid_bounds(period)
            query = query.where(dated_at >= start, dated_at < end)
        if customer_id is not None:
            query = query.where(QuoteRow.customer_id == customer_id)
        if statuses is not None:
            query = query.where(QuoteRow.status.in_(sorted(status.value for status in statuses)))
        return [
            QuoteSummary(
                ref=SourceRef(
                    kind=SourceKind.QUOTE,
                    id=row.id,
                    number=str(DocumentNumber(Series(row.series), row.year, row.number)),
                    issue_date=spain_date(row.dated_at),
                ),
                customer_id=CustomerId(row.customer_id),
                customer_name=row.customer_name,
                status=QuoteStatus(row.status),
                current_version_id=QuoteVersionId(row.version_id),
                historical_base=None,
                valid_until=row.valid_until,
            )
            for row in await self._run(query)
        ]

    # ---------------------------------------------------------------- cobros

    @_bounded
    async def unpaid_invoices(
        self, *, customer_id: CustomerId | None, limit: int
    ) -> tuple[UnpaidInvoice, ...]:
        tenant_id = self._scope.tenant_id
        # Lo cobrable y lo pendiente se filtran también aquí, en céntimos, para
        # que el LIMIT cuente solo facturas sin cobrar: leerlas todas para
        # filtrarlas fuera no escala. Repite ``collectible_amount`` y
        # ``pending_balance`` del dominio; la aplicación vuelve a decidir con
        # ellas y ``test_reglas_del_dominio_en_sql`` compara los dos caminos.
        paid = (
            select(func.sum(type_coerce(PaymentRow.amount, Integer)))
            .where(
                PaymentRow.tenant_id == InvoiceRow.tenant_id, PaymentRow.invoice_id == InvoiceRow.id
            )
            .scalar_subquery()
        )
        collectible = type_coerce(InvoiceRow.total_amount, Integer) - type_coerce(
            InvoiceRow.withholding_amount, Integer
        )
        query = (
            select(
                InvoiceRow.id,
                InvoiceRow.series,
                InvoiceRow.issue_year,
                InvoiceRow.number,
                InvoiceRow.issue_date,
                InvoiceRow.due_date,
                InvoiceRow.customer_id,
                CustomerRow.name.label("customer_name"),
                InvoiceRow.total_amount,
                InvoiceRow.withholding_amount,
                paid.label("paid"),
                self._corrected(CorrectionType.SUBSTITUTION).label("substituted"),
                self._corrected(CorrectionType.DIFFERENCE).label("corrected_by_difference"),
            )
            .join(
                CustomerRow,
                and_(
                    CustomerRow.tenant_id == InvoiceRow.tenant_id,
                    CustomerRow.id == InvoiceRow.customer_id,
                ),
            )
            .where(
                InvoiceRow.tenant_id == tenant_id,
                InvoiceRow.status == _ISSUED,
                collectible > func.coalesce(paid, literal(0, Integer)),
            )
            .order_by(InvoiceRow.due_date.asc().nulls_last(), InvoiceRow.issue_date, InvoiceRow.id)
            .limit(limit)
        )
        if customer_id is not None:
            query = query.where(InvoiceRow.customer_id == customer_id)
        return tuple(
            UnpaidInvoice(
                ref=_issued_ref(row),
                customer_id=CustomerId(row.customer_id),
                customer_name=row.customer_name,
                collectible=collectible_amount(row.total_amount, row.withholding_amount),
                paid=Money.zero() if row.paid is None else cents_to_money(int(row.paid)),
                due_date=row.due_date,
                substituted=row.substituted,
                corrected_by_difference=row.corrected_by_difference,
            )
            for row in await self._run(query)
        )

    @staticmethod
    def _corrected(kind: CorrectionType) -> Any:  # noqa: ANN401 - expresión EXISTS
        """Si la cita una rectificativa emitida de esa clase (índice por factura rectificada)."""
        corrective = aliased(InvoiceRow)
        return exists(
            select(1)
            .select_from(InvoiceCorrectionRow)
            .join(
                corrective,
                and_(
                    corrective.tenant_id == InvoiceCorrectionRow.tenant_id,
                    corrective.id == InvoiceCorrectionRow.corrective_invoice_id,
                ),
            )
            .where(
                InvoiceCorrectionRow.tenant_id == InvoiceRow.tenant_id,
                InvoiceCorrectionRow.rectified_invoice_id == InvoiceRow.id,
                corrective.status == _ISSUED,
                corrective.correction_type == kind.value,
            )
        )

    # ---------------------------------------------------------------- numeración

    @_bounded
    async def printed_invoice_numbers(self, year: int) -> tuple[str, ...]:
        header = HistoricalInvoiceRow
        query = (
            select(header.number)
            .where(
                header.tenant_id == self._scope.tenant_id,
                header.issue_date.between(date(year, 1, 1), date(year, 12, 31)),
            )
            .order_by(header.issue_date.desc(), header.number.desc())
        )
        return tuple((await self._run(query)).scalars())
