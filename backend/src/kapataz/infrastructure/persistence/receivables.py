"""Listado de facturas con su saldo en SQL (``Receivables``, RF-FA-06, RF-FA-14).

El saldo sale de ``balance_sql``, que repite las reglas del dominio. Los
filtros de cobro se quedan con la factura que lleva el saldo de su grupo.
"""

from collections.abc import Mapping
from datetime import date
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.receivables import (
    InvoiceCursor,
    InvoiceFilter,
    InvoiceListItem,
    InvoiceReference,
    OverdueSummary,
)
from kapataz.domain.billing.codes import BillingPhase, InvoiceStatus
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.customers.model import CustomerId
from kapataz.infrastructure.persistence.balance_sql import (
    BALANCE_COLUMNS,
    BALANCES_CTE,
    balance_from_row,
    balance_parameters,
)
from kapataz.infrastructure.persistence.like import escape_like
from kapataz.infrastructure.persistence.money import cents_to_money
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

# ``vat_known``: como ``InvoiceView.vat_pending``, para no enseñar el total de
# una factura suelta a la que le faltan datos para decidir el IVA.
_LISTED: Final = f"""
{BALANCES_CTE},
listed AS (
    SELECT i.id, i.status, i.correction_type, i.phase_type, i.series, i.issue_year, i.number,
           i.customer_id, COALESCE(i.recipient_name, c.name) AS customer_name, i.description,
           i.issue_date, i.due_date, i.total_amount,
           CASE i.status WHEN 'draft' THEN 0 ELSE 1 END AS section,
           COALESCE(i.issued_at, i.created_at) AS sorted_at,
           i.status = 'issued' OR i.quote_version_id IS NOT NULL OR i.recipient_type = 'business'
               OR (i.recipient_type IS NOT NULL AND i.dwelling_over_two_years IS NOT NULL)
               OR COALESCE((SELECT bool_and(l.outside_works) FROM public.invoice_lines l
                            WHERE l.tenant_id = i.tenant_id AND l.invoice_id = i.id), false)
               AS vat_known,
           EXISTS (SELECT 1 FROM links k WHERE k.rectified = i.id
                   AND k.correction_type = 'difference') AS rectified,
           m.substituted_by, b.carrier_id, b.pending, b.overdue, b.paid, {BALANCE_COLUMNS}
    FROM public.invoices i
    JOIN public.customers c ON c.tenant_id = i.tenant_id AND c.id = i.customer_id
    LEFT JOIN members m ON m.id = i.id
    LEFT JOIN balances b ON b.group_id = m.group_id AND m.substituted_by IS NULL
    WHERE i.tenant_id = :tenant AND (
        CAST(:pattern AS text) IS NULL
        OR public.customer_name_key(COALESCE(i.recipient_name, c.name)) LIKE
           '%' || public.customer_name_key(CAST(:pattern AS text)) || '%'
        OR public.customer_name_key(
               i.series || '-' || i.issue_year || '-' ||
               lpad(i.number::text, GREATEST(4, length(i.number::text)), '0')
           ) LIKE '%' || public.customer_name_key(CAST(:pattern AS text)) || '%'
    )
)
"""  # noqa: S608 - solo se interpolan constantes
_CONDITIONS: Final[Mapping[InvoiceFilter, str]] = {
    InvoiceFilter.ALL: "true",
    InvoiceFilter.DRAFT: "l.status = 'draft'",
    InvoiceFilter.UNPAID: "l.carrier_id = l.id AND l.pending > 0",
    InvoiceFilter.OVERDUE: "l.carrier_id = l.id AND l.overdue > 0",
    InvoiceFilter.PAID: "l.carrier_id = l.id AND l.pending = 0 AND l.paid > 0",
    InvoiceFilter.REFUND_DUE: "l.carrier_id = l.id AND l.pending < 0",
}
_OVERDUE: Final = (
    "SELECT COUNT(*) AS total, COALESCE(SUM(overdue), 0) AS amount FROM balances WHERE overdue > 0"
)
_AFTER: Final = (
    "(l.section > :section OR (l.section = :section AND (l.sorted_at, l.id) < (:at, :after_id)))"
)


class SqlReceivables:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def page(
        self,
        *,
        wanted: InvoiceFilter,
        search: str | None,
        after: InvoiceCursor | None,
        limit: int,
        today: date,
    ) -> tuple[InvoiceListItem, ...]:
        conditions = [_CONDITIONS[wanted]]
        parameters = self._parameters(search, today) | {"limit": limit}
        if after is not None:
            conditions.append(_AFTER)
            parameters |= {
                "section": 0 if after.status is InvoiceStatus.DRAFT else 1,
                "at": after.at,
                "after_id": after.id,
            }
        # Solo se interpolan las constantes de este módulo; los datos van como parámetros.
        query = f"""{_LISTED}
            SELECT l.*,
                   c.series AS carrier_series, c.issue_year AS carrier_year,
                   c.number AS carrier_number,
                   s.series AS substitute_series, s.issue_year AS substitute_year,
                   s.number AS substitute_number
            FROM listed l
            LEFT JOIN public.invoices c
                ON c.tenant_id = :tenant AND c.id = l.carrier_id AND l.carrier_id <> l.id
            LEFT JOIN public.invoices s ON s.tenant_id = :tenant AND s.id = l.substituted_by
            WHERE {" AND ".join(conditions)}
            ORDER BY l.section, l.sorted_at DESC, l.id DESC
            LIMIT :limit
        """  # noqa: S608
        statement = text(query)  # nosemgrep
        rows = await self._session.execute(statement, parameters)
        return tuple(_to_item(row) for row in rows)

    async def counts(self, *, search: str | None, today: date) -> Mapping[InvoiceFilter, int]:
        columns = ", ".join(
            f"COUNT(*) FILTER (WHERE {condition}) AS {wanted.value}_count"
            for wanted, condition in _CONDITIONS.items()
        )
        query = f"{_LISTED} SELECT {columns} FROM listed l"  # noqa: S608
        # Solo se interpolan las constantes de este módulo; los datos van como parámetros.
        statement = text(query)  # nosemgrep
        row = (await self._session.execute(statement, self._parameters(search, today))).one()
        return {wanted: getattr(row, f"{wanted.value}_count") for wanted in InvoiceFilter}

    async def overdue(self, *, today: date) -> OverdueSummary:
        # Solo se interpolan constantes; los datos van como parámetros.
        statement = text(f"{BALANCES_CTE} {_OVERDUE}")  # nosemgrep
        parameters = balance_parameters(self._scope.tenant_id, today)
        row = (await self._session.execute(statement, parameters)).one()
        return OverdueSummary(count=row.total, amount=cents_to_money(int(row.amount)))

    def _parameters(self, search: str | None, today: date) -> dict[str, object]:
        pattern = None if not search else escape_like(search)
        return balance_parameters(self._scope.tenant_id, today) | {"pattern": pattern}


def _to_item(row: Any) -> InvoiceListItem:  # noqa: ANN401 - fila de SQLAlchemy
    return InvoiceListItem(
        id=InvoiceId(row.id),
        status=InvoiceStatus(row.status),
        is_corrective=row.correction_type is not None,
        phase=None if row.phase_type is None else BillingPhase(row.phase_type),
        number=_number(row.series, row.issue_year, row.number),
        customer_id=CustomerId(row.customer_id),
        customer_name=row.customer_name,
        description=row.description,
        issue_date=row.issue_date,
        due_date=row.due_date,
        total=cents_to_money(row.total_amount) if row.vat_known else None,
        balance=None if row.carrier_id is None else balance_from_row(row),
        balance_of=_reference(
            row.carrier_id, row.carrier_series, row.carrier_year, row.carrier_number
        ),
        substituted_by=_reference(
            row.substituted_by, row.substitute_series, row.substitute_year, row.substitute_number
        ),
        rectified=row.rectified,
        sorted_at=row.sorted_at,
    )


def _number(series: str, year: int | None, number: int | None) -> DocumentNumber | None:
    return None if year is None or number is None else DocumentNumber(Series(series), year, number)


def _reference(
    invoice_id: Any,  # noqa: ANN401 - columna de SQLAlchemy
    series: str | None,
    year: int | None,
    number: int | None,
) -> InvoiceReference | None:
    if series is None or year is None or number is None:
        return None
    return InvoiceReference(InvoiceId(invoice_id), DocumentNumber(Series(series), year, number))
