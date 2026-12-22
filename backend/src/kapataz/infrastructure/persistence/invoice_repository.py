"""Repositorio de facturas y rectificativas, con sus líneas (RF-FA-01 a RF-FA-05, RN-F-02).

Las columnas de importe son una copia de lo que calcula el dominio
(``Invoice.totals``) para poder consultarlas; al leer, la factura vuelve a
calcularlos de sus líneas. El CHECK ``ck_invoices_amounts`` impide además
guardar una copia que no cuadre (defensa en profundidad, ADR-009); no calcula
nada por su cuenta. Una factura emitida solo se escribe una vez, al
pasar de borrador a emitida; después, los triggers de la base de datos
impiden cualquier cambio (RN-F-02).

Un borrador se lee con todas las reglas vigentes, porque todavía se puede
editar. Una emitida se lee con sus importes guardados (``IssuedAmounts``): el
dominio comprueba su estructura y que esos importes cuadran con las líneas,
pero no le vuelve a aplicar las reglas de emisión, para que una regla más
estricta no impida leer lo que ya se emitió (RN-F-02).
"""

from collections.abc import Collection
from dataclasses import replace
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, Select, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import (
    BillingPhase,
    CorrectionType,
    InvoiceStatus,
    InvoiceType,
    LineOrigin,
    RecipientType,
)
from kapataz.domain.billing.errors import (
    InvoiceAlreadyIssuedError,
    InvoiceModifiedError,
    InvoiceNotFoundError,
)
from kapataz.domain.billing.ids import InvoiceId, QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.invoice import (
    CorrectiveInvoice,
    Guarantee,
    Invoice,
    IssuedAmounts,
    RectifiedInvoice,
)
from kapataz.domain.billing.line_item import LineItem, RectifiedLine
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.party import Party
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.tax import OperationClass, RegimeKey, TaxRate, VatTreatment
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.infrastructure.persistence.issuer_contact import contact_values, to_contact
from kapataz.infrastructure.persistence.tables import (
    InvoiceCorrectionRow,
    InvoiceLineRow,
    InvoiceRow,
    QuoteVersionRow,
)
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

_DRAFT = InvoiceStatus.DRAFT.value


class SqlInvoiceRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add_draft(self, invoice: Invoice) -> None:
        self._scope.check(invoice.tenant_id)
        _require_draft(invoice)
        self._session.add(InvoiceRow(**_invoice_values(invoice)))
        await self._session.flush()
        await self._insert_lines(invoice)
        if isinstance(invoice, CorrectiveInvoice):
            for position, item in enumerate(invoice.rectified, start=1):
                self._session.add(
                    InvoiceCorrectionRow(
                        tenant_id=invoice.tenant_id,
                        corrective_invoice_id=invoice.id,
                        rectified_invoice_id=item.invoice_id,
                        position=position,
                        rectified_base=item.rectified_base,
                        rectified_tax=item.rectified_tax,
                    )
                )
            await self._session.flush()

    async def has_issued(self) -> bool:
        found = await self._session.scalar(
            select(InvoiceRow.id)
            .where(
                InvoiceRow.tenant_id == self._scope.tenant_id,
                InvoiceRow.status == InvoiceStatus.ISSUED.value,
            )
            .limit(1)
        )
        return found is not None

    async def issued_ids(self) -> frozenset[InvoiceId]:
        rows = await self._session.scalars(
            select(InvoiceRow.id).where(
                InvoiceRow.tenant_id == self._scope.tenant_id,
                InvoiceRow.status == InvoiceStatus.ISSUED.value,
            )
        )
        return frozenset(InvoiceId(row) for row in rows)

    async def get(self, invoice_id: InvoiceId) -> Invoice | None:
        return await self._load(invoice_id, for_update=False)

    async def get_for_update(self, invoice_id: InvoiceId) -> Invoice | None:
        return await self._load(invoice_id, for_update=True)

    async def list_for_quote(self, quote_id: QuoteId) -> tuple[Invoice, ...]:
        tenant_id = self._scope.tenant_id
        ids = await self._session.scalars(
            select(InvoiceRow.id)
            .join(
                QuoteVersionRow,
                (QuoteVersionRow.tenant_id == InvoiceRow.tenant_id)
                & (QuoteVersionRow.id == InvoiceRow.quote_version_id),
            )
            .where(InvoiceRow.tenant_id == tenant_id, QuoteVersionRow.quote_id == quote_id)
            .order_by(InvoiceRow.created_at, InvoiceRow.id)
        )
        # Pocas por presupuesto: una por fase y tipo de IVA.
        found = [await self.get(InvoiceId(invoice_id)) for invoice_id in ids.all()]
        return tuple(invoice for invoice in found if invoice is not None)

    async def list_group(self, invoice_ids: Collection[InvoiceId]) -> tuple[Invoice, ...]:
        found = set(invoice_ids)
        # Una vuelta por cada eslabón de la cadena de rectificativas: una o dos.
        while True:
            rows = await self._session.execute(
                self._corrections(InvoiceStatus.ISSUED).where(
                    or_(
                        InvoiceCorrectionRow.corrective_invoice_id.in_(list(found)),
                        InvoiceCorrectionRow.rectified_invoice_id.in_(list(found)),
                    )
                )
            )
            linked = {InvoiceId(invoice_id) for row in rows for invoice_id in row}
            if linked <= found:
                break
            found |= linked
        invoices = [await self.get(invoice_id) for invoice_id in found]
        return tuple(
            sorted(
                (invoice for invoice in invoices if invoice is not None and invoice.is_issued),
                key=lambda invoice: (invoice.issued_at, invoice.id),
            )
        )

    async def corrective_draft(self, invoice_ids: Collection[InvoiceId]) -> InvoiceId | None:
        found = await self._session.scalar(
            self._corrections(InvoiceStatus.DRAFT)
            .where(InvoiceCorrectionRow.rectified_invoice_id.in_(list(invoice_ids)))
            .order_by(InvoiceRow.created_at, InvoiceRow.id)
            .limit(1)
        )
        return None if found is None else InvoiceId(found)

    async def last_business_withholding(self) -> Percentage | None:
        row = (
            await self._session.execute(
                select(InvoiceRow.withholding_pct)
                .where(
                    InvoiceRow.tenant_id == self._scope.tenant_id,
                    InvoiceRow.status == InvoiceStatus.ISSUED.value,
                    InvoiceRow.recipient_type == RecipientType.BUSINESS.value,
                    InvoiceRow.invoice_type.not_like("R%"),
                )
                .order_by(InvoiceRow.issued_at.desc(), InvoiceRow.id.desc())
                .limit(1)
            )
        ).first()
        return (
            None if row is None or row.withholding_pct is None else Percentage(row.withholding_pct)
        )

    def _corrections(self, status: InvoiceStatus) -> Select[UUID, UUID]:
        """Cada cita de las rectificativas en ese estado: la que corrige y la corregida."""
        return (
            select(
                InvoiceCorrectionRow.corrective_invoice_id,
                InvoiceCorrectionRow.rectified_invoice_id,
            )
            .join(
                InvoiceRow,
                (InvoiceRow.tenant_id == InvoiceCorrectionRow.tenant_id)
                & (InvoiceRow.id == InvoiceCorrectionRow.corrective_invoice_id),
            )
            .where(
                InvoiceCorrectionRow.tenant_id == self._scope.tenant_id,
                InvoiceRow.status == status.value,
            )
        )

    async def save_draft(self, invoice: Invoice) -> Invoice:
        self._scope.check(invoice.tenant_id)
        _require_draft(invoice)
        # La cabecera primero: bloquea la fila antes de tocar las líneas, igual
        # que la emisión, y así dos cambios del mismo borrador no se cruzan.
        await self._update_draft_row(
            invoice,
            InvoiceRow.lock_version == invoice.lock_version,
            lock_version=invoice.lock_version + 1,
        )
        await self._session.execute(
            delete(InvoiceLineRow).where(
                InvoiceLineRow.tenant_id == self._scope.tenant_id,
                InvoiceLineRow.invoice_id == invoice.id,
            )
        )
        await self._insert_lines(invoice)
        return replace(invoice, lock_version=invoice.lock_version + 1)

    async def delete_draft(self, invoice_id: InvoiceId) -> None:
        result = await self._session.execute(
            delete(InvoiceRow).where(
                InvoiceRow.tenant_id == self._scope.tenant_id,
                InvoiceRow.id == invoice_id,
                InvoiceRow.status == _DRAFT,
            )
        )
        if _rowcount(result) != 1:
            await self._raise_not_draft(invoice_id)

    async def mark_issued(self, invoice: Invoice) -> None:
        self._scope.check(invoice.tenant_id)
        if not invoice.is_issued:
            msg = "mark_issued recibe la factura ya emitida por el dominio."
            raise ValueError(msg)
        await self._update_draft_row(invoice)

    # ------------------------------------------------------------ internas

    async def _update_draft_row(
        self, invoice: Invoice, *conditions: ColumnElement[bool], **changes: int
    ) -> None:
        values = _invoice_values(invoice) | changes
        for key in ("id", "tenant_id", "created_at"):
            values.pop(key)
        result = await self._session.execute(
            update(InvoiceRow)
            .where(
                InvoiceRow.tenant_id == self._scope.tenant_id,
                InvoiceRow.id == invoice.id,
                InvoiceRow.status == _DRAFT,
                *conditions,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if _rowcount(result) != 1:
            await self._raise_not_draft(invoice.id)

    async def _raise_not_draft(self, invoice_id: InvoiceId) -> None:
        """Por qué un cambio no ha encontrado su borrador."""
        status = await self._session.scalar(
            select(InvoiceRow.status).where(
                InvoiceRow.tenant_id == self._scope.tenant_id, InvoiceRow.id == invoice_id
            )
        )
        if status is None:
            raise InvoiceNotFoundError("La factura no existe.")
        if status == _DRAFT:
            raise InvoiceModifiedError("La factura ha cambiado desde que la abriste.")
        msg = "Una factura emitida no se modifica; se corrige con una rectificativa."
        raise InvoiceAlreadyIssuedError(msg)

    async def _insert_lines(self, invoice: Invoice) -> None:
        for position, line in enumerate(invoice.lines, start=1):
            self._session.add(
                InvoiceLineRow(
                    id=uuid4(),
                    tenant_id=invoice.tenant_id,
                    invoice_id=invoice.id,
                    position=position,
                    description=line.description,
                    quantity=line.quantity.value,
                    unit_price=line.unit_price,
                    discount_pct=None if line.discount is None else line.discount.value,
                    is_material=line.is_material,
                    outside_works=line.outside_works,
                    origin=None if line.origin is None else line.origin.value,
                    quote_line_id=line.quote_line_id,
                    prior_invoice_id=line.prior_invoice_id,
                    unit=line.unit,
                    rectified_invoice_id=(
                        None if line.rectifies is None else line.rectifies.invoice_id
                    ),
                    rectified_position=None if line.rectifies is None else line.rectifies.position,
                    corrected_quantity=line.corrected_quantity,
                )
            )
        await self._session.flush()

    async def _load(self, invoice_id: InvoiceId, *, for_update: bool) -> Invoice | None:
        tenant_id = self._scope.tenant_id
        if for_update:
            # Primero el bloqueo y después la lectura: si hubo que esperar, la
            # sentencia que bloquea devolvería las líneas de antes.
            await self._session.execute(
                select(InvoiceRow.id)
                .where(InvoiceRow.tenant_id == tenant_id, InvoiceRow.id == invoice_id)
                .with_for_update()
            )
        # La cabecera y las líneas, en una sola sentencia: dos podrían mezclar lo
        # de antes y lo de después de un guardado (R7-B-03).
        rows = (
            await self._session.execute(
                select(InvoiceRow, InvoiceLineRow)
                .outerjoin(
                    InvoiceLineRow,
                    (InvoiceLineRow.tenant_id == InvoiceRow.tenant_id)
                    & (InvoiceLineRow.invoice_id == InvoiceRow.id),
                )
                .where(InvoiceRow.tenant_id == tenant_id, InvoiceRow.id == invoice_id)
                .order_by(InvoiceLineRow.position)
                .execution_options(populate_existing=True)
            )
        ).all()
        if not rows:
            return None
        row = rows[0][0]
        lines = tuple(_to_line(line_row) for _, line_row in rows if line_row is not None)
        issued_amounts = _issued_amounts(row)
        if not InvoiceType(row.invoice_type).is_corrective:
            return Invoice(
                **_common_fields(row, lines),
                invoice_type=InvoiceType(row.invoice_type),
                issued_amounts=issued_amounts,
            )
        return CorrectiveInvoice(
            **_common_fields(row, lines),
            invoice_type=InvoiceType(row.invoice_type),
            issued_amounts=issued_amounts,
            correction_type=CorrectionType(_required(row.correction_type)),
            rectified=await self._rectified(invoice_id),
            reason=_required(row.correction_reason),
        )

    async def _rectified(self, invoice_id: InvoiceId) -> tuple[RectifiedInvoice, ...]:
        tenant_id = self._scope.tenant_id
        rows = await self._session.execute(
            select(InvoiceCorrectionRow, InvoiceRow)
            .join(
                InvoiceRow,
                (InvoiceRow.tenant_id == InvoiceCorrectionRow.tenant_id)
                & (InvoiceRow.id == InvoiceCorrectionRow.rectified_invoice_id),
            )
            .where(
                InvoiceCorrectionRow.tenant_id == tenant_id,
                InvoiceCorrectionRow.corrective_invoice_id == invoice_id,
            )
            .order_by(InvoiceCorrectionRow.position)
        )
        return tuple(
            RectifiedInvoice(
                invoice_id=InvoiceId(correction.rectified_invoice_id),
                number=_number(rectified),
                issue_date=_required(rectified.issue_date),
                rectified_base=correction.rectified_base,
                rectified_tax=correction.rectified_tax,
            )
            for correction, rectified in rows
        )


def _require_draft(invoice: Invoice) -> None:
    if invoice.is_issued:
        msg = "Una factura emitida no se modifica; se corrige con una rectificativa."
        raise InvoiceAlreadyIssuedError(msg)


def _rowcount(result: object) -> int:
    count = getattr(result, "rowcount", None)
    if not isinstance(count, int):  # pragma: no cover - UPDATE y DELETE siempre lo dan
        msg = "La base de datos no devolvió el número de filas."
        raise TypeError(msg)
    return count


def _invoice_values(invoice: Invoice) -> dict[str, Any]:
    totals = invoice.totals
    corrective = invoice if isinstance(invoice, CorrectiveInvoice) else None
    number = invoice.number
    rate = invoice.treatment.rate
    issuer, recipient = invoice.issuer, invoice.recipient
    return {
        "id": invoice.id,
        "tenant_id": invoice.tenant_id,
        "customer_id": invoice.customer_id,
        "quote_version_id": invoice.quote_version_id,
        "status": invoice.status.value,
        "invoice_type": invoice.invoice_type.value,
        "correction_type": None if corrective is None else corrective.correction_type.value,
        "correction_reason": None if corrective is None else corrective.reason,
        "phase_type": None if invoice.phase_type is None else invoice.phase_type.value,
        "series": invoice.series.code,
        "issue_year": None if number is None else number.year,
        "number": None if number is None else number.sequence,
        "issue_date": invoice.issue_date,
        "issued_at": invoice.issued_at,
        "operation_date": invoice.operation_date,
        "due_date": invoice.due_date,
        "description": invoice.description,
        "regime_key": invoice.regime_key.value,
        "operation_class": invoice.treatment.operation_class.value,
        "tax_rate": None if rate is None else int(rate.percent),
        # La v1 no emite operaciones exentas (VatTreatment solo admite S1 y S2).
        "exemption_cause": None,
        "recipient_type": None if invoice.recipient_type is None else invoice.recipient_type.value,
        "dwelling_over_two_years": invoice.dwelling_over_two_years,
        "gross_amount": invoice.gross_amount,
        "withholding_pct": _percentage(invoice.withholding_rate),
        "guarantee_pct": None if invoice.guarantee is None else invoice.guarantee.rate.value,
        "guarantee_due_date": None if invoice.guarantee is None else invoice.guarantee.due_date,
        "base_total": totals.base,
        "tax_total": totals.tax,
        "total_amount": totals.total_amount,
        "withholding_amount": totals.withholding,
        "guarantee_amount": totals.guarantee,
        "amount_due": totals.amount_due,
        "issuer_name": None if issuer is None else issuer.name,
        "issuer_tax_id": None if issuer is None else str(issuer.tax_id),
        "issuer_address": None if issuer is None else issuer.address,
        "recipient_name": None if recipient is None else recipient.name,
        "recipient_tax_id": None if recipient is None else str(recipient.tax_id),
        "recipient_address": None if recipient is None else recipient.address,
        **contact_values(invoice.issuer_contact),
        "created_at": invoice.created_at,
        "lock_version": invoice.lock_version,
    }


def _issued_amounts(row: InvoiceRow) -> IssuedAmounts | None:
    """Importes guardados de una emitida; un borrador no los tiene (se recalculan)."""
    if row.status != InvoiceStatus.ISSUED.value:
        return None
    return IssuedAmounts(
        base=row.base_total,
        tax=row.tax_total,
        total_amount=row.total_amount,
        withholding=row.withholding_amount,
        guarantee=row.guarantee_amount,
        amount_due=row.amount_due,
    )


def _common_fields(row: InvoiceRow, lines: tuple[LineItem, ...]) -> dict[str, Any]:
    """Campos comunes a ``Invoice`` y ``CorrectiveInvoice``; el dominio comprueba su estructura."""
    issued = row.status == InvoiceStatus.ISSUED.value
    return {
        "id": InvoiceId(row.id),
        "tenant_id": TenantId(row.tenant_id),
        "customer_id": CustomerId(row.customer_id),
        "series": Series(row.series),
        "treatment": VatTreatment(
            OperationClass(row.operation_class),
            None if row.tax_rate is None else TaxRate(Decimal(row.tax_rate)),
        ),
        "lines": lines,
        "created_at": row.created_at,
        "description": row.description,
        "regime_key": RegimeKey(row.regime_key),
        "phase_type": None if row.phase_type is None else BillingPhase(row.phase_type),
        "quote_version_id": (
            None if row.quote_version_id is None else QuoteVersionId(row.quote_version_id)
        ),
        "recipient_type": None if row.recipient_type is None else RecipientType(row.recipient_type),
        "dwelling_over_two_years": row.dwelling_over_two_years,
        "gross_amount": row.gross_amount,
        "withholding_rate": (
            None if row.withholding_pct is None else Percentage(row.withholding_pct)
        ),
        "guarantee": (
            None
            if row.guarantee_pct is None or row.guarantee_due_date is None
            else Guarantee(rate=Percentage(row.guarantee_pct), due_date=row.guarantee_due_date)
        ),
        "operation_date": row.operation_date,
        "due_date": row.due_date,
        "status": InvoiceStatus(row.status),
        "number": _number(row) if issued else None,
        "issue_date": row.issue_date,
        "issued_at": row.issued_at,
        "issuer": _party(row.issuer_name, row.issuer_tax_id, row.issuer_address),
        "recipient": _party(row.recipient_name, row.recipient_tax_id, row.recipient_address),
        "issuer_contact": to_contact(row),
        "lock_version": row.lock_version,
    }


def _to_line(row: InvoiceLineRow) -> LineItem:
    return LineItem(
        description=row.description,
        quantity=Quantity(row.quantity),
        unit_price=row.unit_price,
        discount=None if row.discount_pct is None else Percentage(row.discount_pct),
        is_material=row.is_material,
        outside_works=row.outside_works,
        origin=None if row.origin is None else LineOrigin(row.origin),
        quote_line_id=None if row.quote_line_id is None else QuoteLineId(row.quote_line_id),
        prior_invoice_id=None if row.prior_invoice_id is None else InvoiceId(row.prior_invoice_id),
        unit=row.unit,
        rectifies=(
            None
            if row.rectified_invoice_id is None
            else RectifiedLine(
                InvoiceId(row.rectified_invoice_id), _required(row.rectified_position)
            )
        ),
        corrected_quantity=row.corrected_quantity,
    )


def _number(row: InvoiceRow) -> DocumentNumber:
    return DocumentNumber(Series(row.series), _required(row.issue_year), _required(row.number))


def _party(name: str | None, tax_id: str | None, address: str | None) -> Party | None:
    # Un borrador no tiene partes; una emitida las tiene enteras (CHECK de
    # ``invoices``). Una fila a medias llega como None y la rechaza ``Invoice``.
    if name is None or tax_id is None or address is None:
        return None
    return Party(name, TaxId(tax_id), address)


def _percentage(value: Percentage | None) -> Decimal | None:
    return None if value is None else value.value


def _required[T](value: T | None) -> T:
    if value is None:
        msg = "Falta un dato que la base de datos garantiza para esta fila."
        raise ValueError(msg)
    return value
