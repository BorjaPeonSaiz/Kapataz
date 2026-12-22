"""El libro de facturas emitidas en SQL (``InvoiceBookReader``, RF-FA-09).

Lee los importes y las partes que se guardaron al emitir, sin reconstruir cada
factura. Lo que sustituye una rectificativa se resta después, con la regla del
dominio. Filtra por la cuenta fijada y RLS vuelve a hacerlo.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.invoice_book import InvoiceBookEntry
from kapataz.domain.billing.codes import CorrectionType, InvoiceStatus, InvoiceType
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.tax import TaxRate
from kapataz.infrastructure.persistence.tables import InvoiceCorrectionRow, InvoiceRow
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

# Una cita de una rectificativa y la factura que corrige.
type _Citation = tuple[InvoiceCorrectionRow, InvoiceRow]


class SqlInvoiceBook:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def entries(self, period: DateRange, *, limit: int) -> tuple[InvoiceBookEntry, ...]:
        rows = (
            await self._session.scalars(
                select(InvoiceRow)
                .where(
                    InvoiceRow.tenant_id == self._scope.tenant_id,
                    InvoiceRow.status == InvoiceStatus.ISSUED.value,
                    InvoiceRow.issue_date.between(period.start, period.end),
                )
                .order_by(InvoiceRow.issue_date, InvoiceRow.series, InvoiceRow.number)
                .limit(limit)
            )
        ).all()
        cited = await self._cited([row.id for row in rows if row.correction_type is not None])
        return tuple(_entry(row, cited[row.id]) for row in rows)

    async def _cited(self, corrective_ids: Collection[UUID]) -> dict[UUID, list[_Citation]]:
        cited: dict[UUID, list[_Citation]] = defaultdict(list)
        if not corrective_ids:
            return cited
        rows = await self._session.execute(
            select(InvoiceCorrectionRow, InvoiceRow)
            .join(
                InvoiceRow,
                (InvoiceRow.tenant_id == InvoiceCorrectionRow.tenant_id)
                & (InvoiceRow.id == InvoiceCorrectionRow.rectified_invoice_id),
            )
            .where(
                InvoiceCorrectionRow.tenant_id == self._scope.tenant_id,
                InvoiceCorrectionRow.corrective_invoice_id.in_(corrective_ids),
            )
            .order_by(InvoiceCorrectionRow.position)
        )
        for correction, rectified in rows:
            cited[correction.corrective_invoice_id].append((correction, rectified))
        return cited


def _entry(row: InvoiceRow, cited: Sequence[_Citation]) -> InvoiceBookEntry:
    correction = None if row.correction_type is None else CorrectionType(row.correction_type)
    substitution = correction is CorrectionType.SUBSTITUTION
    return InvoiceBookEntry(
        number=_number(row),
        issue_date=_required(row.issue_date),
        operation_date=row.operation_date,
        invoice_type=InvoiceType(row.invoice_type),
        customer_tax_id=_required(row.recipient_tax_id),
        customer_name=_required(row.recipient_name),
        description=_required(row.description),
        base=row.base_total,
        tax_rate=None if row.tax_rate is None else TaxRate(Decimal(row.tax_rate)),
        tax=row.tax_total,
        withholding_rate=None if row.withholding_pct is None else Percentage(row.withholding_pct),
        withholding=row.withholding_amount,
        total=row.total_amount,
        rectifies=tuple(_number(rectified) for _, rectified in cited),
        correction_type=correction,
        rectified=(
            (
                _sum(item.rectified_base for item, _ in cited),
                _sum(item.rectified_tax for item, _ in cited),
            )
            if substitution
            else None
        ),
        rectified_withholding=(
            sum_money(rectified.withholding_amount for _, rectified in cited)
            if substitution
            else None
        ),
    )


def _sum(amounts: Iterable[Money | None]) -> Money:
    return sum_money(_required(amount) for amount in amounts)


def _number(row: InvoiceRow) -> DocumentNumber:
    return DocumentNumber(Series(row.series), _required(row.issue_year), _required(row.number))


def _required[T](value: T | None) -> T:
    if value is None:  # pragma: no cover - CHECK de una emitida en ``invoices``
        msg = "Falta un dato que la base de datos garantiza para una emitida."
        raise ValueError(msg)
    return value
