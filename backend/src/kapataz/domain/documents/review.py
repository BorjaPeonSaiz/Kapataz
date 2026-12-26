"""Motivos de revisión y validación aritmética por código (RF-IN-04, RF-IN-05, RN-F-06, RN-02).

Todo son funciones puras sobre una ``Extraction``. El LLM extrae lo impreso;
las cuentas las hace este módulo (RN-02), con el redondeo de ``Money``.

Tolerancias de redondeo:

- Todo redondeo es a céntimos con ROUND_HALF_UP (RN-03). No hay margen de
  céntimos: un céntimo de diferencia es un error, y así lo trata la verdad de
  referencia (una cuota impresa de 869,76 € sobre 4.141,75 € al 21 % espera
  «cuota_iva_no_cuadra»; ``Money.round`` da 869,77 €).
- Se admiten los dos órdenes de redondeo habituales en los programas de
  facturación, porque los dos aplican bien la regla:
  - en una línea, cantidad × precio × (1 − descuento) redondeado una vez, o
    el bruto redondeado menos el descuento redondeado;
  - en la cuota, base × tipo redondeada una vez (RN-03), o la suma de las
    cuotas de cada línea redondeadas.
- Las sumas son exactas: base = suma de líneas, total = base + cuota −
  retención de IRPF, líquido = total − garantía. Sumar importes con dos
  decimales no redondea nada.
- Cada cuenta se comprueba con los importes **impresos** de sus entradas, no
  con los recalculados. Así un error rompe solo su cuenta y el motivo dice
  dónde está: una base mal sumada no arrastra un «total no cuadra» si el total
  se sumó bien sobre esa base (ADR-020, verdad de referencia).
- Si falta un dato que una cuenta necesita, esa cuenta no se comprueba: el
  hueco ya lo señala ``falta_dato``, que bloquea la aprobación.

Documentos de un proveedor (ADR-036): las mismas cuentas, con menos datos
obligatorios. Un albarán o una oferta pueden no llevar número, importes,
desglose ni total; una factura de compra, no, porque suma en lo comprado
(RN-16). El NIF del proveedor puede ser de otro país de la UE, y un abono
puede imprimir el precio en positivo y el importe en negativo.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from kapataz.domain.billing.errors import InvalidAmountError
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.tax_id import TaxId, domestic_tax_id, eu_vat_country
from kapataz.domain.documents.errors import InvalidExtractionError
from kapataz.domain.documents.extraction import (
    Confidence,
    DocumentKind,
    Extracted,
    ExtractedLine,
    ExtractedVatRow,
    Extraction,
    ExtractionOrigin,
    line_label,
)
from kapataz.domain.documents.issuer import IssuerDoubt
from kapataz.domain.documents.unit_price import UnitPrice, line_amount
from kapataz.domain.money_format import format_euros


class ReviewSeverity(StrEnum):
    """Qué exige un motivo para poder aprobar (RF-IN-06).

    - ``BLOCKING``: hay que corregirlo; sin ese dato no hay histórico que guardar.
    - ``NEEDS_ACKNOWLEDGMENT``: se corrige o se acepta expresamente («Mantener
      el total tal como está»); el histórico conserva el documento como es.
    - ``INFORMATIVE``: pide mirar el campo; aprobar ya es la confirmación.
    """

    BLOCKING = "blocking"
    NEEDS_ACKNOWLEDGMENT = "needs_acknowledgment"
    INFORMATIVE = "informative"


class ReviewReasonCode(StrEnum):
    """Motivo por el que un documento queda en «requiere revisión».

    Los valores son los de ``expected_review_reasons`` de la verdad de
    referencia (ADR-020) donde existen; los demás siguen su estilo.
    """

    LINE_MISMATCH = "linea_no_cuadra"
    BASE_MISMATCH = "base_no_cuadra"
    VAT_MISMATCH = "cuota_iva_no_cuadra"
    WITHHOLDING_MISMATCH = "retencion_no_cuadra"
    TOTAL_MISMATCH = "total_no_cuadra"
    GUARANTEE_MISMATCH = "garantia_no_cuadra"
    AMOUNT_DUE_MISMATCH = "liquido_no_cuadra"
    MISSING_CUSTOMER_TAX_ID = "falta_nif_cliente"
    INVALID_TAX_ID = "nif_no_valido"
    MISSING_DATA = "falta_dato"
    LOW_CONFIDENCE = "confianza_baja"
    SUSPICIOUS_CONTENT = "contenido_sospechoso"
    UNCERTAIN_ISSUER = "emisor_dudoso"
    POSSIBLE_DUPLICATE = "posible_duplicado"

    @property
    def severity(self) -> ReviewSeverity:
        # El emisor dudoso no se «acepta»: se resuelve eligiendo la clase (RN-14).
        if self in (ReviewReasonCode.MISSING_DATA, ReviewReasonCode.UNCERTAIN_ISSUER):
            return ReviewSeverity.BLOCKING
        if self is ReviewReasonCode.LOW_CONFIDENCE:
            return ReviewSeverity.INFORMATIVE
        return ReviewSeverity.NEEDS_ACKNOWLEDGMENT

    @property
    def is_arithmetic(self) -> bool:
        return self in _ARITHMETIC_CODES


_ARITHMETIC_CODES = frozenset(
    {
        ReviewReasonCode.LINE_MISMATCH,
        ReviewReasonCode.BASE_MISMATCH,
        ReviewReasonCode.VAT_MISMATCH,
        ReviewReasonCode.WITHHOLDING_MISMATCH,
        ReviewReasonCode.TOTAL_MISMATCH,
        ReviewReasonCode.GUARANTEE_MISMATCH,
        ReviewReasonCode.AMOUNT_DUE_MISMATCH,
    },
)


class SuspiciousContentSource(StrEnum):
    """Dónde apareció el texto dirigido al sistema (RN-05, ADR-019)."""

    TEXT = "text"
    OCR = "ocr"
    METADATA = "metadata"


@dataclass(frozen=True, slots=True)
class SuspiciousContent:
    """Hallazgo de instrucciones dirigidas al sistema dentro de un documento.

    No guarda el texto inyectado: no hace falta para revisar, puede ser largo o
    llevar datos personales, y repetirlo en la pantalla sería darle altavoz. Lo
    detecta la aplicación (``ingeniero-ia``); el dominio solo lo convierte en
    motivo. El texto sigue siendo dato y nunca instrucción (RN-05).
    """

    source: SuspiciousContentSource
    page: int | None = None

    def __post_init__(self) -> None:
        if self.source is SuspiciousContentSource.METADATA and self.page is not None:
            raise InvalidExtractionError("Los metadatos del PDF no están en ninguna página.")
        if self.page is not None and self.page < 1:
            raise InvalidExtractionError("Las páginas se numeran desde 1.")


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewReason:
    """Un motivo de revisión con su texto legible y, si es una cuenta, los importes.

    ``detail`` es el texto para el usuario, en español y en minúscula inicial,
    como en el escenario «Extracción que no cuadra». ``field`` es la ruta del
    campo que resaltar (``Extraction.fields``). ``printed`` y ``expected`` van
    juntos: lo impreso y lo que sale de la cuenta, para que la pantalla pueda
    componer su propio texto con i18n (RNF-11).
    """

    code: ReviewReasonCode
    detail: str
    field: str | None = None
    printed: Money | None = None
    expected: Money | None = None

    def __post_init__(self) -> None:
        if not self.detail.strip():
            raise InvalidExtractionError("Un motivo de revisión necesita un texto legible.")
        if (self.printed is None) != (self.expected is None):
            raise InvalidExtractionError("Lo impreso y lo esperado van juntos.")
        if self.printed is not None and not self.code.is_arithmetic:
            raise InvalidExtractionError("Solo un motivo aritmético lleva importes.")
        if self.printed is not None and self.printed == self.expected:
            raise InvalidExtractionError("Un importe que cuadra no es un motivo de revisión.")

    @property
    def severity(self) -> ReviewSeverity:
        return self.code.severity

    @property
    def difference(self) -> Money | None:
        """Impreso − esperado: positivo si el documento declara de más."""
        if self.printed is None or self.expected is None:
            return None
        return self.printed - self.expected


# ------------------------------------------------------------ entrada


def review_reasons(
    extraction: Extraction,
    suspicious_content: Iterable[SuspiciousContent] = (),
    doubt: IssuerDoubt | None = None,
    *,
    duplicate: bool = False,
) -> tuple[ReviewReason, ...]:
    """Todos los motivos de un documento, de los que bloquean a los informativos."""
    return (
        *issuer_reasons(doubt),
        *data_reasons(extraction),
        *duplicate_reasons(duplicate=duplicate),
        *suspicious_content_reasons(suspicious_content),
        *arithmetic_reasons(extraction),
        *tax_id_reasons(extraction),
        *confidence_reasons(extraction),
    )


def pending_for_approval(
    reasons: Iterable[ReviewReason],
    acknowledged: frozenset[ReviewReasonCode],
) -> tuple[ReviewReason, ...]:
    """Motivos que aún impiden aprobar: los que bloquean y los no aceptados.

    Se acepta por código: «mantener el total tal como está» vale para todos los
    motivos de ese código del documento.
    """
    return tuple(
        reason
        for reason in reasons
        if reason.severity is ReviewSeverity.BLOCKING
        or (
            reason.severity is ReviewSeverity.NEEDS_ACKNOWLEDGMENT
            and reason.code not in acknowledged
        )
    )


# ------------------------------------------------------------ aritmética (RF-IN-05)


def arithmetic_reasons(extraction: Extraction) -> tuple[ReviewReason, ...]:
    """Coherencia aritmética de lo impreso: líneas, bases, cuotas, retenciones, total y líquido.

    Recibe la extracción tal cual (lo impreso) y devuelve un motivo por cada
    cuenta que no cuadra, con el importe impreso y el esperado. Una tupla
    vacía es que todo lo comprobable cuadra.
    """
    return (
        *_line_reasons(extraction),
        *_base_reasons(extraction),
        *_vat_reasons(extraction),
        *_share_reasons(
            extraction.withholding_rate,
            extraction.withholding_amount,
            _printed_base(extraction),
            code=ReviewReasonCode.WITHHOLDING_MISMATCH,
            field="withholding_amount",
            what="la retención de IRPF",
        ),
        *_share_reasons(
            extraction.guarantee_rate,
            extraction.guarantee_amount,
            _printed_base(extraction),
            code=ReviewReasonCode.GUARANTEE_MISMATCH,
            field="guarantee_amount",
            what="la retención de garantía",
        ),
        *_total_reasons(extraction),
        *_amount_due_reasons(extraction),
    )


def _line_reasons(extraction: Extraction) -> Iterator[ReviewReason]:
    for index, line in enumerate(extraction.lines):
        quantity, price, printed = line.quantity.value, line.unit_price.value, line.amount.value
        if quantity is None or price is None or printed is None:
            continue
        candidates = _line_candidates(quantity, price, line.discount.value)
        if extraction.kind.is_supplier and printed.is_negative() and not price.is_negative():
            # Un abono: la cantidad se guarda en positivo y el importe resta (RN-16).
            candidates = tuple(None if amount is None else -amount for amount in candidates)
        if printed not in candidates:
            yield _mismatch(
                ReviewReasonCode.LINE_MISMATCH,
                f"el importe de {line_label(index)} no coincide con la cantidad por el precio",
                field=f"lines[{index}].amount",
                printed=printed,
                expected=candidates[0],
            )


def _line_base(quantity: Quantity, price: UnitPrice, discount: Percentage | None) -> Money | None:
    """``line_amount``, o None si no cabe en Money, que solo pasa con datos absurdos."""
    try:
        return line_amount(quantity, price, discount)
    except InvalidAmountError:
        return None


def _line_candidates(
    quantity: Quantity, price: UnitPrice, discount: Percentage | None
) -> tuple[Money | None, ...]:
    single = _line_base(quantity, price, discount)
    if discount is None:
        return (single,)
    gross = _rounded(quantity.as_fraction() * price.as_fraction())
    if gross is None:
        return (single,)
    # El descuento es como mucho el 100 % del bruto: siempre cabe en Money.
    rebate = Money.round(gross.as_fraction() * discount.as_fraction())
    return (single, gross - rebate)


def _base_reasons(extraction: Extraction) -> Iterator[ReviewReason]:
    rows = extraction.vat_breakdown
    row_bases = [row.base.value for row in rows]
    amounts = [_line_amount(line) for line in extraction.lines]
    if not rows or not amounts or None in row_bases or None in amounts:
        return
    line_bases = [amount.as_fraction() for amount in amounts if amount is not None]
    groups = _lines_by_row(extraction)
    if len(rows) == 1 or groups is None:
        yield from _sum_mismatch(
            ReviewReasonCode.BASE_MISMATCH,
            "la base no coincide con la suma de las líneas",
            field="vat_breakdown[0].base" if len(rows) == 1 else None,
            printed=_sum(row_bases),
            expected=sum(line_bases, Fraction(0)),
        )
        return
    for index, (row, members) in enumerate(zip(rows, groups, strict=True)):
        yield from _sum_mismatch(
            ReviewReasonCode.BASE_MISMATCH,
            f"la base {_row_rate(row)} no coincide con la suma de sus líneas",
            field=f"vat_breakdown[{index}].base",
            printed=_sum([row.base.value]),
            expected=sum((line_bases[i] for i in members), Fraction(0)),
        )


def _vat_reasons(extraction: Extraction) -> Iterator[ReviewReason]:
    rows = extraction.vat_breakdown
    groups = _lines_by_row(extraction)
    reverse_charge = extraction.reverse_charge.value is True
    for index, row in enumerate(rows):
        base, printed, rate = row.base.value, row.amount.value, row.rate.value
        if base is None or printed is None:
            continue
        which = "" if len(rows) == 1 else f" {_row_rate(row)}"
        if rate is None:
            if not reverse_charge:
                continue
            # RN-F-05: con inversión del sujeto pasivo la cuota es cero.
            candidates: tuple[Money | None, ...] = (Money.zero(),)
            detail = f"con inversión del sujeto pasivo la cuota de IVA{which} es cero"
        else:
            members = None if groups is None else groups[index]
            candidates = (
                _rounded(base.as_fraction() * rate.as_fraction()),
                _per_line_tax(extraction.lines, members, rate),
            )
            detail = f"la cuota de IVA{which} no coincide con la base por el tipo"
        if printed not in candidates:
            yield _mismatch(
                ReviewReasonCode.VAT_MISMATCH,
                detail,
                field=f"vat_breakdown[{index}].amount",
                printed=printed,
                expected=candidates[0],
            )


def _per_line_tax(
    lines: Sequence[ExtractedLine], members: Sequence[int] | None, rate: Percentage
) -> Money | None:
    """Suma de las cuotas de cada línea, redondeadas una a una; None si no se puede saber."""
    if members is None:
        return None
    total = Fraction(0)
    for index in members:
        amount = _line_amount(lines[index])
        tax = None if amount is None else _rounded(amount.as_fraction() * rate.as_fraction())
        if tax is None:
            return None
        total += tax.as_fraction()
    return _exact(total)


def _share_reasons(
    rate_field: Extracted[Percentage],
    amount_field: Extracted[Money],
    base: Fraction | None,
    *,
    code: ReviewReasonCode,
    field: str,
    what: str,
) -> Iterator[ReviewReason]:
    rate, printed = rate_field.value, amount_field.value
    if rate is None or printed is None or base is None:
        return
    expected = _rounded(base * rate.as_fraction())
    if printed != expected:
        yield _mismatch(
            code,
            f"{what} no coincide con la base por el tipo",
            field=field,
            printed=printed,
            expected=expected,
        )


def _total_reasons(extraction: Extraction) -> Iterator[ReviewReason]:
    printed = extraction.total.value
    base = _printed_base(extraction)
    tax = _sum([row.amount.value for row in extraction.vat_breakdown])
    withholding = _known_share(extraction.withholding_rate, extraction.withholding_amount)
    if printed is None or base is None or tax is None or withholding is None:
        return
    yield from _sum_mismatch(
        ReviewReasonCode.TOTAL_MISMATCH,
        "el total no coincide con base + IVA − IRPF",
        field="total",
        printed=printed.as_fraction(),
        expected=base + tax - withholding,
    )


def _amount_due_reasons(extraction: Extraction) -> Iterator[ReviewReason]:
    printed, total = extraction.amount_due.value, extraction.total.value
    guarantee = _known_share(extraction.guarantee_rate, extraction.guarantee_amount)
    if printed is None or total is None or guarantee is None:
        return
    yield from _sum_mismatch(
        ReviewReasonCode.AMOUNT_DUE_MISMATCH,
        "el líquido a percibir no coincide con el total menos la garantía",
        field="amount_due",
        printed=printed.as_fraction(),
        expected=total.as_fraction() - guarantee,
    )


def _sum_mismatch(
    code: ReviewReasonCode,
    detail: str,
    *,
    field: str | None,
    printed: Fraction | None,
    expected: Fraction,
) -> Iterator[ReviewReason]:
    # Las sumas se hacen con Fraction y no con Money: con datos absurdos (una
    # cantidad mal leída) la suma podría pasar del máximo de Money, y eso es un
    # motivo de revisión, no un error del programa.
    if printed is None or printed == expected:
        return
    yield _mismatch(code, detail, field=field, printed=_exact(printed), expected=_exact(expected))


def _mismatch(
    code: ReviewReasonCode,
    detail: str,
    *,
    field: str | None,
    printed: Money | None,
    expected: Money | None,
) -> ReviewReason:
    if printed is None or expected is None:
        return ReviewReason(code=code, detail=detail, field=field)
    difference = format_euros(abs(printed - expected))
    return ReviewReason(
        code=code,
        detail=f"{detail} (diferencia {difference})",
        field=field,
        printed=printed,
        expected=expected,
    )


def _line_amount(line: ExtractedLine) -> Money | None:
    """Base de la línea: la impresa o, si no está, cantidad × precio (RN-03)."""
    if line.amount.value is not None:
        return line.amount.value
    quantity, price = line.quantity.value, line.unit_price.value
    if quantity is None or price is None:
        return None
    return _line_base(quantity, price, line.discount.value)


def _lines_by_row(extraction: Extraction) -> tuple[tuple[int, ...], ...] | None:
    """Índices de las líneas de cada fila del desglose; None si no se pueden repartir.

    Con una fila, todas. Con varias, cada línea va a la fila de su tipo; si
    alguna no tiene tipo o lleva uno que no está en el desglose, no se puede
    saber a qué fila suma y solo se comprueba la base total.
    """
    rows = extraction.vat_breakdown
    lines = extraction.lines
    if len(rows) == 1:
        return (tuple(range(len(lines))),)
    groups = tuple(
        tuple(i for i, line in enumerate(lines) if line.vat_rate.value == row.rate.value)
        for row in rows
    )
    if sum(len(group) for group in groups) != len(lines):
        return None
    return groups


def _printed_base(extraction: Extraction) -> Fraction | None:
    if not extraction.vat_breakdown:
        return None
    return _sum([row.base.value for row in extraction.vat_breakdown])


def _known_share(rate: Extracted[Percentage], amount: Extracted[Money]) -> Fraction | None:
    """Importe de una retención: el impreso, cero si no hay, None si hay tipo sin importe."""
    if amount.value is not None:
        return amount.value.as_fraction()
    return Fraction(0) if rate.value is None else None


def _sum(amounts: Sequence[Money | None]) -> Fraction | None:
    if None in amounts:
        return None
    return sum((a.as_fraction() for a in amounts if a is not None), Fraction(0))


def _rounded(value: Fraction) -> Money | None:
    """Redondeo de RN-03; None si no cabe en Money, que solo pasa con datos absurdos."""
    try:
        return Money.round(value)
    except InvalidAmountError:
        return None


def _exact(value: Fraction) -> Money | None:
    # Una suma de importes con dos decimales es exacta: round no redondea nada.
    return _rounded(value)


def _row_rate(row: ExtractedVatRow) -> str:
    rate = row.rate.value
    return "sin tipo de IVA" if rate is None else f"al {_percent(rate)}"


# ------------------------------------------------------------ datos (RN-F-06)


def data_reasons(extraction: Extraction) -> tuple[ReviewReason, ...]:
    """Datos sin los que no hay histórico que guardar: bloquean la aprobación."""
    labels = {field.path: field.label for field in extraction.fields()}
    reasons = [
        ReviewReason(code=ReviewReasonCode.MISSING_DATA, detail=f"falta {labels[path]}", field=path)
        for path in _missing_paths(extraction)
    ]
    if not extraction.lines:
        reasons.append(
            ReviewReason(
                code=ReviewReasonCode.MISSING_DATA,
                detail="no se ha leído ninguna línea",
                field="lines",
            ),
        )
    if not extraction.vat_breakdown and _is_complete_kind(extraction.kind):
        reasons.append(
            ReviewReason(
                code=ReviewReasonCode.MISSING_DATA,
                detail="falta el desglose del IVA",
                field="vat_breakdown",
            ),
        )
    return tuple(reasons)


def _is_complete_kind(kind: DocumentKind) -> bool:
    """Si la clase exige número, importes, desglose y total: todas menos albarán y oferta."""
    return kind not in (DocumentKind.SUPPLIER_DELIVERY_NOTE, DocumentKind.SUPPLIER_OFFER)


def _missing_paths(extraction: Extraction) -> Iterator[str]:
    # La otra parte del documento: el proveedor de una compra o el cliente de una venta.
    party, prefix = (
        (extraction.issuer, "issuer")
        if extraction.kind.is_supplier
        else (extraction.customer, "customer")
    )
    complete = _is_complete_kind(extraction.kind)
    if not party.name.is_present:
        yield f"{prefix}.name"
    if complete and not extraction.number.is_present:
        yield "number"
    if not extraction.issue_date.is_present:
        yield "issue_date"
    yield from _missing_line_paths(extraction.lines, amounts=complete)
    yield from _missing_row_paths(extraction)
    if extraction.withholding_rate.is_present and not extraction.withholding_amount.is_present:
        yield "withholding_amount"
    if extraction.guarantee_rate.is_present and not extraction.guarantee_amount.is_present:
        yield "guarantee_amount"
    if complete and not extraction.total.is_present:
        yield "total"


def _missing_line_paths(lines: Sequence[ExtractedLine], *, amounts: bool) -> Iterator[str]:
    for index, line in enumerate(lines):
        if not line.concept.is_present:
            yield f"lines[{index}].concept"
        if amounts and _line_amount(line) is None:
            yield f"lines[{index}].amount"


def _missing_row_paths(extraction: Extraction) -> Iterator[str]:
    # Sin tipo solo se entiende con inversión del sujeto pasivo.
    reverse_charge = extraction.reverse_charge.value is True
    for index, row in enumerate(extraction.vat_breakdown):
        if not row.rate.is_present and not reverse_charge:
            yield f"vat_breakdown[{index}].rate"
        if not row.base.is_present:
            yield f"vat_breakdown[{index}].base"
        if not row.amount.is_present:
            yield f"vat_breakdown[{index}].amount"


# ------------------------------------------------------------ NIF (RN-F-06)


def tax_id_reasons(extraction: Extraction) -> tuple[ReviewReason, ...]:
    """Factura sin NIF del cliente (RF-IN-05, RN-F-06) y NIF que no son un NIF español válido."""
    reasons: list[ReviewReason] = []
    customer_tax_id = extraction.customer.tax_id.value
    if extraction.kind is DocumentKind.INVOICE and customer_tax_id is None:
        reasons.append(
            ReviewReason(
                code=ReviewReasonCode.MISSING_CUSTOMER_TAX_ID,
                detail="la factura no lleva el NIF del cliente",
                field="customer.tax_id",
            ),
        )
    supplier = extraction.kind.is_supplier
    for prefix, who, printed in (
        ("issuer", "del proveedor" if supplier else "del emisor", extraction.issuer.tax_id.value),
        ("customer", "del destinatario" if supplier else "del cliente", customer_tax_id),
    ):
        if printed is None or (
            supplier and prefix == "issuer" and eu_vat_country(printed) is not None
        ):
            continue
        if TaxId.from_printed(domestic_tax_id(printed)) is None:
            reasons.append(
                ReviewReason(
                    code=ReviewReasonCode.INVALID_TAX_ID,
                    detail=(
                        f"el NIF {who} no parece válido: la letra o el número de control "
                        "no cuadran con el resto"
                    ),
                    field=f"{prefix}.tax_id",
                ),
            )
    return tuple(reasons)


# ------------------------------------------------------------ posible duplicado (RF-IN-05)


def duplicate_reasons(*, duplicate: bool) -> tuple[ReviewReason, ...]:
    """Se acepta con «No es el mismo»; si lo es, el usuario excluye uno de los dos."""
    if not duplicate:
        return ()
    return (
        ReviewReason(
            code=ReviewReasonCode.POSSIBLE_DUPLICATE,
            detail="ya tienes otro documento con el mismo emisor, número y fecha",
        ),
    )


# ------------------------------------------------------------ emisor dudoso (RN-14)


_DOUBT_DETAILS = {
    IssuerDoubt.NO_PROFESSIONAL_TAX_ID: "«Mis datos» no tiene tu NIF",
    IssuerDoubt.ISSUER_TAX_ID_MISSING: "no se ha leído el NIF de quien lo emite",
    IssuerDoubt.ISSUER_TAX_ID_NOT_VALID: "el NIF de quien lo emite no se reconoce",
    IssuerDoubt.ISSUER_IS_NOT_PROFESSIONAL: "lo emite otro NIF, no el tuyo",
    IssuerDoubt.ISSUER_IS_PROFESSIONAL: "lo emite tu NIF",
    IssuerDoubt.RECIPIENT_IS_NOT_PROFESSIONAL: "va dirigido a otro NIF, no al tuyo",
    IssuerDoubt.RECIPIENT_IS_PROFESSIONAL: "lo emite tu NIF y va dirigido a tu NIF",
}


def issuer_reasons(doubt: IssuerDoubt | None) -> tuple[ReviewReason, ...]:
    """Emisor dudoso: el usuario tiene que decir si el documento es suyo o de un proveedor."""
    if doubt is None:
        return ()
    return (
        ReviewReason(
            code=ReviewReasonCode.UNCERTAIN_ISSUER,
            detail=(
                "no está claro si este documento es tuyo o de un proveedor: "
                f"{_DOUBT_DETAILS[doubt]}"
            ),
        ),
    )


# ------------------------------------------------------------ confianza (RF-IN-04)


def confidence_reasons(extraction: Extraction) -> tuple[ReviewReason, ...]:
    """Campos de confianza baja de una extracción del modelo.

    Una extracción corregida ya la ha revisado el usuario campo a campo
    (RF-IN-06): no vuelve a pedir que se mire lo que acaba de mirar.
    """
    if extraction.origin is not ExtractionOrigin.MODEL:
        return ()
    return tuple(
        ReviewReason(
            code=ReviewReasonCode.LOW_CONFIDENCE,
            detail=f"no estamos seguros de haber leído bien {field.label}",
            field=field.path,
        )
        for field in extraction.fields()
        if field.extracted.confidence is Confidence.LOW
    )


# ------------------------------------------------------------ contenido sospechoso (RN-05)


def suspicious_content_reasons(
    findings: Iterable[SuspiciousContent],
) -> tuple[ReviewReason, ...]:
    return tuple(
        ReviewReason(
            code=ReviewReasonCode.SUSPICIOUS_CONTENT,
            detail=(
                "el documento contiene texto con instrucciones dirigidas al sistema"
                f"{_where(finding)}; se trata como dato y no se ha seguido"
            ),
        )
        for finding in findings
    )


def _where(finding: SuspiciousContent) -> str:
    if finding.source is SuspiciousContentSource.METADATA:
        return " (en los metadatos del PDF)"
    if finding.page is None:
        return ""
    return f" (página {finding.page})"


# ------------------------------------------------------------ formato


def _percent(rate: Percentage) -> str:
    """Porcentaje en formato español, sin ceros sobrantes: 21 %, 10,5 %."""
    text = f"{rate.value.normalize():f}"
    return f"{text.replace('.', ',')} %"
