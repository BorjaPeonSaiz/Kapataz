"""Preparar una rectificativa (RF-FA-04, RN-F-03, ``docs/08`` §10.2, ADR-037).

El usuario dice **qué ha pasado** (``CorrectionCause``) y cómo tenía que ser;
la clase, el tipo y los importes los pone el dominio:

- **Por diferencias:** una línea por cada cambio, con la diferencia de base
  entre lo correcto y lo que hay facturado **hoy** de esa línea. Lo que hay hoy
  es la línea original más lo que ya ajustaron otras rectificativas
  (``LineItem.rectifies``): corregir dos veces la misma línea no resta dos veces.
- **Por sustitución:** el contenido correcto entero. Cita la factura y las
  rectificativas por diferencias que ya tenía, para no restar nada dos veces.

Se corrige siempre la factura, nunca una rectificativa por diferencias; y de
una sustituida, la que la sustituye.

La correspondencia de cada motivo con R1 o R4 es provisional y la confirma el
asesor fiscal. R2 y R3 (concurso e impago) no se ofrecen (D9).
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Final
from uuid import UUID

from kapataz.domain.aeat_limits import MAX_DESCRIPTION_LENGTH
from kapataz.domain.billing.balance import substitutions
from kapataz.domain.billing.calculation import line_base, tax_breakdown, totals_from_gross
from kapataz.domain.billing.codes import (
    BillingPhase,
    CorrectionType,
    InvoiceType,
    LineOrigin,
    RecipientType,
)
from kapataz.domain.billing.errors import (
    CorrectionNotAvailableError,
    InvalidInvoiceError,
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
)
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import (
    CorrectiveInvoice,
    Invoice,
    RectifiedInvoice,
    advance_line,
)
from kapataz.domain.billing.invoice_vat import phase_vat
from kapataz.domain.billing.line_item import (
    MAX_LINE_DESCRIPTION_LENGTH,
    LineItem,
    RectifiedLine,
)
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.phases import CorrectionProposal
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.tax import VatTreatment
from kapataz.domain.billing.works_vat import WorksLine, requires_dwelling_age
from kapataz.domain.money_format import format_decimal, format_euros


class CorrectionCause(StrEnum):
    """Qué ha pasado, en las palabras de la pantalla (D9 de la propuesta 02)."""

    # Cliente, NIF, domicilio o descripción.
    WRONG_DATA = "wrong_data"
    # Una cantidad o un precio equivocado.
    WRONG_AMOUNT = "wrong_amount"
    # Un descuento, una devolución de material o un trabajo quitado.
    WORK_CHANGED = "work_changed"
    WRONG_VAT = "wrong_vat"
    # No tenía que existir o era para otro cliente.
    NOT_DUE = "not_due"


@dataclass(frozen=True, slots=True)
class CorrectionRule:
    invoice_type: InvoiceType
    correction_type: CorrectionType
    reason: str


CORRECTION_RULES: Final[Mapping[CorrectionCause, CorrectionRule]] = MappingProxyType(
    {
        CorrectionCause.WRONG_DATA: CorrectionRule(
            InvoiceType.R4,
            CorrectionType.SUBSTITUTION,
            "Corrección de los datos de la factura {number}",
        ),
        CorrectionCause.WRONG_AMOUNT: CorrectionRule(
            InvoiceType.R4,
            CorrectionType.DIFFERENCE,
            "Corrección de cantidades o precios de la factura {number}",
        ),
        CorrectionCause.WORK_CHANGED: CorrectionRule(
            InvoiceType.R1,
            CorrectionType.DIFFERENCE,
            "Descuento, devolución o trabajo no realizado de la factura {number}",
        ),
        CorrectionCause.WRONG_VAT: CorrectionRule(
            InvoiceType.R1,
            CorrectionType.SUBSTITUTION,
            "Corrección del IVA de la factura {number}",
        ),
        CorrectionCause.NOT_DUE: CorrectionRule(
            InvoiceType.R4,
            CorrectionType.DIFFERENCE,
            "Anulación de la factura {number}, que no correspondía emitir",
        ),
    }
)
_AMOUNT_CAUSES = frozenset({CorrectionCause.WRONG_AMOUNT, CorrectionCause.WORK_CHANGED})
# Quien no actúa como empresario: no se le puede subir la cuota de una factura
# ya emitida (art. 89.Tres de la Ley del IVA, RN-F-13).
_NOT_IN_BUSINESS = frozenset({RecipientType.PRIVATE, RecipientType.COMMUNITY})

OVERBILLING_LINE_TEMPLATE: Final = "Rectificación de la factura {number} de {issue_date}"


@dataclass(frozen=True, slots=True, kw_only=True)
class CorrectLine:
    """Cómo tenía que ser una línea. Sin cantidad, ese trabajo no se ha hecho."""

    position: int
    quantity: Quantity | None
    unit_price: Money
    discount: Percentage | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CorrectVat:
    """Los datos correctos que deciden el IVA de la obra (RN-F-13).

    ``lines`` dice, de las líneas que cambian, si son material y si quedan
    fuera de la obra.
    """

    recipient_type: RecipientType
    dwelling_over_two_years: bool | None
    reverse_charge: bool = False
    lines: Mapping[int, tuple[bool, bool]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True, kw_only=True)
class CorrectionRequest:
    """Qué ha pasado y cómo tenía que ser.

    - ``lines``: en una corrección de importes, solo las líneas que cambian.
    - ``gross_amount``: en la de un anticipo, lo cobrado de verdad, con IVA.
    - ``line_texts``: en la de datos, el texto correcto de una línea.
    - ``vat``: en la del IVA.
    """

    cause: CorrectionCause
    reason: str | None = None
    description: str | None = None
    lines: tuple[CorrectLine, ...] = ()
    gross_amount: Money | None = None
    line_texts: Mapping[int, str] = field(default_factory=dict)
    vat: CorrectVat | None = None

    def __post_init__(self) -> None:
        cause = self.cause
        if (
            ((self.lines or self.gross_amount is not None) and cause not in _AMOUNT_CAUSES)
            or (self.line_texts and cause is not CorrectionCause.WRONG_DATA)
            or (self.vat is not None) != (cause is CorrectionCause.WRONG_VAT)
        ):
            raise InvalidInvoiceError("Los datos de la corrección no son los de ese motivo.")
        positions = [line.position for line in self.lines]
        if len(set(positions)) != len(positions):
            raise InvalidInvoiceError("Una línea solo se corrige una vez en la rectificativa.")


@dataclass(frozen=True, slots=True, kw_only=True)
class CorrectionTarget:
    """La factura que se corrige, con lo que ya la ha corregido.

    ``phase`` es la de la factura original, también si se corrige la que la
    sustituye. ``differences`` son las rectificativas por diferencias emitidas
    que la citan. ``inherited``, las que citan a las facturas a las que
    sustituye: van copiadas en ella sin decir de qué línea son, así que una
    línea se corrige desde lo que dejaron.
    """

    invoice: Invoice
    phase: BillingPhase
    differences: tuple[CorrectiveInvoice, ...]
    inherited: tuple[CorrectiveInvoice, ...] = ()
    replaced: frozenset[InvoiceId] = frozenset()

    @property
    def net_base(self) -> Money:
        return sum_money(item.totals.base for item in self._standing)

    @property
    def net_tax(self) -> Money:
        return sum_money(item.totals.tax for item in self._standing)

    def line_base_today(self, position: int) -> Money:
        """Lo facturado de una línea con los ajustes que ya se le han hecho."""
        return self.line(position).base + self.adjusted(position) + self._inherited(position)

    def corrected_before(self, position: int) -> bool:
        """Si a esa línea ya la ha ajustado otra rectificativa, también antes de sustituirla."""
        return not (self.adjusted(position).is_zero() and self._inherited(position).is_zero())

    def adjusted(self, position: int) -> Money:
        """Lo que han ajustado la línea las diferencias que citan a esta factura."""
        cited = RectifiedLine(self.invoice.id, position)
        return sum_money(
            line.base for item in self.differences for line in item.lines if line.rectifies == cited
        )

    def _inherited(self, position: int) -> Money:
        # La que sustituye conserva las posiciones de la sustituida.
        return sum_money(
            line.base
            for item in self.inherited
            for line in item.lines
            if line.rectifies is not None
            and line.rectifies.position == position
            and line.rectifies.invoice_id in self.replaced
        )

    def line(self, position: int) -> LineItem:
        if not 1 <= position <= len(self.invoice.lines):
            raise InvalidInvoiceError("La línea no es de la factura que se corrige.")
        line = self.invoice.lines[position - 1]
        if line.origin is LineOrigin.PRIOR_INVOICE:
            msg = "Lo que se resta de una factura anterior se corrige en esa factura."
            raise InvalidInvoiceError(msg)
        return line

    @property
    def _standing(self) -> tuple[Invoice, ...]:
        return (self.invoice, *self.differences)

    @property
    def _has_shared_difference(self) -> bool:
        return any(len(item.rectified) > 1 for item in self.differences)

    def obstacle(self, cause: CorrectionCause) -> str | None:
        """Por qué no cabe esa corrección, o None. Código de ``CorrectionNotAvailableError``."""
        substitution = CORRECTION_RULES[cause].correction_type is CorrectionType.SUBSTITUTION
        if substitution and self.invoice.guarantee is not None:
            return CorrectionNotAvailableError.GUARANTEE
        # No se sabe cuánto de la rectificativa común es de esta factura.
        whole = substitution or cause is CorrectionCause.NOT_DUE
        if self._has_shared_difference and (whole or self.invoice.gross_amount is not None):
            return CorrectionNotAvailableError.SHARED_CORRECTION
        if cause is CorrectionCause.NOT_DUE and self.net_base.is_zero():
            return CorrectionNotAvailableError.NOTHING_TO_CORRECT
        return None


def correction_target(invoice: Invoice, group: Collection[Invoice]) -> CorrectionTarget:
    """``invoice`` lista para corregirse. ``group`` son las que comparten su saldo."""
    if not invoice.is_issued:
        raise InvoiceNotIssuedError("Un borrador se edita o se borra; no se rectifica.")
    substituted = substitutions(group)
    if invoice.id in substituted:
        raise InvoiceSubstitutedError(substituted[invoice.id])
    if (
        isinstance(invoice, CorrectiveInvoice)
        and invoice.correction_type is CorrectionType.DIFFERENCE
    ):
        raise CorrectionNotAvailableError(CorrectionNotAvailableError.DIFFERENCE_CORRECTIVE)

    def citing(ids: Collection[InvoiceId]) -> tuple[CorrectiveInvoice, ...]:
        return tuple(
            other
            for other in group
            if isinstance(other, CorrectiveInvoice)
            and other.correction_type is CorrectionType.DIFFERENCE
            and any(item.invoice_id in ids for item in other.rectified)
        )

    replaced = _replaced(invoice, group)
    return CorrectionTarget(
        invoice=invoice,
        phase=_original_phase(invoice, group),
        differences=citing({invoice.id}),
        inherited=citing(replaced),
        replaced=replaced,
    )


def _replaced(invoice: Invoice, group: Collection[Invoice]) -> frozenset[InvoiceId]:
    """Las facturas a las que sustituye ``invoice``, también las de antes."""
    by_id = {item.id: item for item in group}
    replaced: set[InvoiceId] = set()
    current: Invoice | None = invoice
    while (
        isinstance(current, CorrectiveInvoice)
        and current.correction_type is CorrectionType.SUBSTITUTION
    ):
        # La primera que cita es la factura que sustituye.
        previous = current.rectified[0].invoice_id
        replaced.add(previous)
        current = by_id.get(previous)
    return frozenset(replaced)


def _original_phase(invoice: Invoice, group: Collection[Invoice]) -> BillingPhase:
    by_id = {item.id: item for item in group}
    original = invoice
    while isinstance(original, CorrectiveInvoice):
        # La primera que cita es la factura que sustituye.
        original = by_id[original.rectified[0].invoice_id]
    if original.phase_type is None:  # pragma: no cover - solo falta en una rectificativa
        msg = "Una factura lleva su fase."
        raise RuntimeError(msg)
    return original.phase_type


@dataclass(frozen=True, slots=True)
class _Content:
    lines: tuple[LineItem, ...]
    treatment: VatTreatment
    recipient_type: RecipientType | None
    dwelling_over_two_years: bool | None
    gross_amount: Money | None


def prepare_correction(
    target: CorrectionTarget,
    request: CorrectionRequest,
    *,
    new_id: InvoiceId,
    created_at: datetime,
    quoted: Iterable[WorksLine] = (),
) -> CorrectiveInvoice:
    """El borrador de la rectificativa de ``target``.

    ``quoted`` son las líneas del presupuesto, si sale de uno: con ellas se
    decide el IVA de un anticipo o de una certificación.
    """
    obstacle = target.obstacle(request.cause)
    if obstacle is not None:
        raise CorrectionNotAvailableError(obstacle)
    rule = CORRECTION_RULES[request.cause]
    if rule.correction_type is CorrectionType.DIFFERENCE:
        content = _differences(target, request)
        cited = [_cite(target.invoice)]
    else:
        content = _replacement(target, request, tuple(quoted))
        cited = [_cite(item, replaced=True) for item in (target.invoice, *target.differences)]
    invoice = target.invoice
    return CorrectiveInvoice(
        id=new_id,
        tenant_id=invoice.tenant_id,
        customer_id=invoice.customer_id,
        series=Series.correctives(),
        treatment=content.treatment,
        lines=content.lines,
        created_at=created_at,
        description=invoice.description if request.description is None else request.description,
        invoice_type=rule.invoice_type,
        correction_type=rule.correction_type,
        rectified=tuple(cited),
        reason=rule.reason.format(number=invoice.number)
        if request.reason is None
        else request.reason,
        quote_version_id=invoice.quote_version_id,
        recipient_type=content.recipient_type,
        dwelling_over_two_years=content.dwelling_over_two_years,
        gross_amount=content.gross_amount,
        withholding_rate=invoice.withholding_rate,
        operation_date=invoice.operation_date,
        # La que sustituye hereda el plazo: corregir un dato no lo alarga.
        due_date=invoice.due_date if rule.correction_type is CorrectionType.SUBSTITUTION else None,
    )


def _cite(invoice: Invoice, *, replaced: bool = False) -> RectifiedInvoice:
    number, issue_date = invoice.number, invoice.issue_date
    if number is None or issue_date is None:  # pragma: no cover - solo se corrigen emitidas
        msg = "Una factura emitida tiene número y fecha."
        raise RuntimeError(msg)
    return RectifiedInvoice(
        invoice_id=invoice.id,
        number=number,
        issue_date=issue_date,
        rectified_base=invoice.totals.base if replaced else None,
        rectified_tax=invoice.totals.tax if replaced else None,
    )


# ------------------------------------------------------------------ por diferencias


def _differences(target: CorrectionTarget, request: CorrectionRequest) -> _Content:
    invoice = target.invoice
    gross: Money | None = None
    lines: tuple[LineItem, ...]
    if invoice.gross_amount is not None:
        gross = _gross_difference(target, request)
        name = invoice.lines[0].description
        lines = (advance_line(gross, invoice.treatment, _fit(f"Rectificación: {name}")),)
        difference = lines[0].base
    else:
        if request.gross_amount is not None:
            raise InvalidInvoiceError("Solo un anticipo se corrige por el importe cobrado.")
        lines = (
            _whole_amount(target)
            if request.cause is CorrectionCause.NOT_DUE
            else _changed_lines(target, request.lines)
        )
        difference = sum_money(line.base for line in lines)
    if not lines or (gross is not None and gross.is_zero()):
        raise CorrectionNotAvailableError(CorrectionNotAvailableError.NOTHING_TO_CORRECT)
    if (target.net_base + difference).is_negative():
        raise CorrectionNotAvailableError(CorrectionNotAvailableError.EXCEEDS_INVOICED)
    return _Content(
        lines=lines,
        treatment=invoice.treatment,
        recipient_type=invoice.recipient_type,
        dwelling_over_two_years=invoice.dwelling_over_two_years,
        gross_amount=gross,
    )


def _gross_difference(target: CorrectionTarget, request: CorrectionRequest) -> Money:
    """En un anticipo se corrige lo cobrado, con IVA incluido."""
    today = target.net_base + target.net_tax
    if request.cause is CorrectionCause.NOT_DUE:
        return -today
    if request.gross_amount is None or request.lines:
        raise InvalidInvoiceError("Un anticipo se corrige por el importe cobrado.")
    if request.gross_amount.is_negative():
        raise InvalidInvoiceError("Lo cobrado no puede ser negativo.")
    return request.gross_amount - today


def _changed_lines(
    target: CorrectionTarget, correct: Iterable[CorrectLine]
) -> tuple[LineItem, ...]:
    lines: list[LineItem] = []
    for item in sorted(correct, key=lambda line: line.position):
        original = target.line(item.position)
        right = (
            Money.zero()
            if item.quantity is None
            else line_base(item.quantity, item.unit_price, item.discount)
        )
        difference = right - target.line_base_today(item.position)
        if difference.is_zero():
            continue
        text = _change_text(original, item, first=not target.corrected_before(item.position))
        quantity = Decimal(0) if item.quantity is None else item.quantity.value
        lines.append(_difference_line(target, item.position, text, difference, quantity))
    return tuple(lines)


def _whole_amount(target: CorrectionTarget) -> tuple[LineItem, ...]:
    """Todo lo que queda facturado, en negativo y línea a línea."""
    lines: list[LineItem] = []
    for position, line in enumerate(target.invoice.lines, start=1):
        today = line.base + target.adjusted(position)
        if not today.is_zero():
            lines.append(_difference_line(target, position, line.description, -today, Decimal(0)))
    # Lo que otra rectificativa quitó de la factura sin decir de qué línea.
    rest = target.net_base + sum_money(line.base for line in lines)
    if not rest.is_zero():
        text = f"Importe ya rectificado de la factura {target.invoice.number}"
        lines.append(LineItem(text, Quantity.one(), -rest))
    return tuple(lines)


def _difference_line(
    target: CorrectionTarget, position: int, text: str, difference: Money, quantity: Decimal
) -> LineItem:
    """La diferencia de una línea, con la cantidad con la que queda (RN-F-11)."""
    return LineItem(
        description=_fit(text),
        quantity=Quantity.one(),
        unit_price=difference,
        rectifies=RectifiedLine(target.invoice.id, position),
        corrected_quantity=quantity,
    )


def _change_text(original: LineItem, correct: CorrectLine, *, first: bool) -> str:
    """«Alicatado de paredes: de 24 a 20 m²». Es contenido de la factura."""
    name, unit = original.description, "" if original.unit is None else f" {original.unit}"
    if correct.quantity is None:
        return f"{name}: no realizado"
    same_price = (original.unit_price, original.discount) == (correct.unit_price, correct.discount)
    if not first or (not same_price and original.quantity != correct.quantity):
        # Ya se corrigió antes, o cambian las dos cosas: se dice cómo queda.
        amount = format_decimal(correct.quantity.value)
        return f"{name}: queda en {amount}{unit} a {format_euros(correct.unit_price)}"
    if same_price:
        before, after = (format_decimal(q.value) for q in (original.quantity, correct.quantity))
        return f"{name}: de {before} a {after}{unit}"
    if original.unit_price != correct.unit_price:
        before, after = format_euros(original.unit_price), format_euros(correct.unit_price)
        return f"{name}: precio de {before} a {after}"
    return f"{name}: descuento"


def _fit(text: str, limit: int = MAX_LINE_DESCRIPTION_LENGTH) -> str:
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


# ------------------------------------------------------------------ por sustitución


def _replacement(
    target: CorrectionTarget, request: CorrectionRequest, quoted: tuple[WorksLine, ...]
) -> _Content:
    """El contenido entero, ya con lo que ajustaron otras rectificativas."""
    invoice = target.invoice
    for position, text in request.line_texts.items():
        if not text.strip():
            raise InvalidInvoiceError("Una línea necesita su texto.")
        target.line(position)
    flags = {} if request.vat is None else request.vat.lines
    for position in flags:
        target.line(position)
    own = tuple(
        _replaced_line(line, request.line_texts.get(position), flags.get(position))
        for position, line in enumerate(invoice.lines, start=1)
    )
    earlier = tuple(
        replace(line, rectifies=None, corrected_quantity=None)
        for item in target.differences
        for line in item.lines
    )
    content = _Content(
        lines=own + earlier,
        treatment=invoice.treatment,
        recipient_type=invoice.recipient_type,
        dwelling_over_two_years=invoice.dwelling_over_two_years,
        gross_amount=None,
    )
    if request.vat is not None:
        content = _with_vat(target, content, request.vat, quoted)
    if invoice.gross_amount is None:
        return content
    # Un anticipo sustituye a otro por lo cobrado, que no cambia al corregir un dato.
    gross = target.net_base + target.net_tax
    line = advance_line(gross, content.treatment, own[0].description)
    return replace(content, lines=(line,), gross_amount=gross)


def _replaced_line(line: LineItem, text: str | None, flags: tuple[bool, bool] | None) -> LineItem:
    changed = line if text is None else replace(line, description=text.strip())
    if flags is None:
        return changed
    return replace(changed, is_material=flags[0], outside_works=flags[1])


def _with_vat(
    target: CorrectionTarget, content: _Content, vat: CorrectVat, quoted: tuple[WorksLine, ...]
) -> _Content:
    if requires_dwelling_age(vat.recipient_type) and vat.dwelling_over_two_years is None:
        raise InvalidInvoiceError("Falta decir si la vivienda tiene más de dos años.")
    treatment = phase_vat(
        target.phase,
        content.lines,
        quoted,
        vat.recipient_type,
        vat.dwelling_over_two_years,
        reverse_charge=vat.reverse_charge,
    ).treatment
    changed = replace(
        content,
        treatment=treatment,
        recipient_type=vat.recipient_type,
        dwelling_over_two_years=vat.dwelling_over_two_years,
    )
    if changed == content and not vat.lines:
        raise CorrectionNotAvailableError(CorrectionNotAvailableError.NOTHING_TO_CORRECT)
    raises = treatment.effective_rate > target.invoice.treatment.effective_rate
    if raises and vat.recipient_type in _NOT_IN_BUSINESS:
        due = tax_breakdown(target.net_base, treatment).tax
        raise CorrectionNotAvailableError(
            CorrectionNotAvailableError.VAT_INCREASE, extra_vat=due - target.net_tax
        )
    return changed


# ------------------------------------------------- lo facturado de más en una obra


def prepare_overbilling_correction(
    proposal: CorrectionProposal,
    invoices: Collection[Invoice],
    *,
    new_id: Callable[[], UUID],
    created_at: datetime,
) -> CorrectiveInvoice:
    """La rectificativa que propone la final cuando se facturó más de lo hecho (RN-F-12).

    ``invoices`` son las de la obra. El motivo detalla lo que se ha quitado del
    presupuesto (art. 80.Dos de la Ley del IVA).
    """
    by_id = {invoice.id: invoice for invoice in invoices}
    cited = [by_id[item.rectified.invoice_id] for item in proposal.items]
    last = cited[0]
    lines = tuple(
        LineItem(
            OVERBILLING_LINE_TEMPLATE.format(
                number=item.rectified.number,
                issue_date=item.rectified.issue_date.strftime("%d/%m/%Y"),
            ),
            Quantity.one(),
            item.base,
        )
        for item in proposal.items
    )
    return CorrectiveInvoice(
        id=InvoiceId(new_id()),
        tenant_id=last.tenant_id,
        customer_id=last.customer_id,
        series=Series.correctives(),
        treatment=proposal.treatment,
        lines=lines,
        created_at=created_at,
        description=last.description,
        invoice_type=proposal.invoice_type,
        correction_type=proposal.correction_type,
        rectified=tuple(_cite(invoice) for invoice in cited),
        reason=_overbilling_reason(proposal),
        quote_version_id=last.quote_version_id,
        recipient_type=last.recipient_type,
        dwelling_over_two_years=last.dwelling_over_two_years,
        gross_amount=_whole_advance(proposal, last),
        withholding_rate=last.withholding_rate,
    )


def _whole_advance(proposal: CorrectionProposal, last: Invoice) -> Money | None:
    """Si se quita un anticipo entero, se quita justo lo cobrado, sin un céntimo suelto."""
    if last.gross_amount is None or len(proposal.items) != 1:
        return None
    (item,) = proposal.items
    gross = -(item.rectified.base + item.rectified.tax)
    whole = item.base == -item.rectified.base
    same_base = totals_from_gross(gross, proposal.treatment).base == item.base
    return gross if whole and same_base else None


def _overbilling_reason(proposal: CorrectionProposal) -> str:
    removed = [
        f"{work.description} (-{format_euros(work.removed_base)})"
        for work in proposal.removed_works
    ]
    if not removed:
        return "Se facturó más que el trabajo realizado"
    return _fit("Trabajos no realizados: " + "; ".join(removed), MAX_DESCRIPTION_LENGTH)
