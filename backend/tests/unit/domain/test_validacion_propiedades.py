"""Pruebas de propiedades de la validación aritmética de la ingesta (RF-IN-05, RN-02, RN-03).

Para cualquier documento coherente, la validación no da ningún motivo. Si se
rompe una sola cuenta como lo hacen los errores sembrados del Bloque 3 (el
resto del documento sumado sobre el valor impreso), da exactamente el motivo
de esa cuenta, con el importe impreso, el esperado y su diferencia.

Los importes coherentes no salen del dominio: se calculan aparte con
``Decimal`` y ``ROUND_HALF_UP`` en un contexto con precisión sobrada.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from kapataz.domain.documents.extraction import Extraction
from kapataz.domain.documents.review import ReviewReasonCode, arithmetic_reasons
from tests.unit.domain.document_factories import ext_line, extraction, vat_row

pytestmark = pytest.mark.req("RF-IN-05")

CENT = Decimal("0.01")
Code = ReviewReasonCode


def _round(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Line:
    quantity: Decimal
    price: Decimal
    discount: Decimal | None

    @property
    def amount(self) -> Decimal:
        with localcontext() as ctx:
            ctx.prec = 60
            exact = self.quantity * self.price
            if self.discount is not None:
                exact = exact * (100 - self.discount) / 100
            return _round(exact)


@dataclass(frozen=True)
class Doc:
    """Documento impreso: cada importe se puede fijar a mano para sembrar un error."""

    lines: tuple[Line, ...]
    rate: Decimal | None
    withholding_rate: Decimal | None
    guarantee_rate: Decimal | None

    @property
    def line_sum(self) -> Decimal:
        return sum((line.amount for line in self.lines), Decimal(0))

    def tax_on(self, base: Decimal) -> Decimal:
        return Decimal("0.00") if self.rate is None else _round(base * self.rate / 100)

    def per_line_tax(self) -> Decimal:
        if self.rate is None:
            return Decimal("0.00")
        rate = self.rate
        return sum((_round(line.amount * rate / 100) for line in self.lines), Decimal(0))

    def share(self, base: Decimal, rate: Decimal | None) -> Decimal:
        return Decimal(0) if rate is None else _round(base * rate / 100)

    def printed(
        self,
        *,
        amounts: tuple[Decimal, ...] | None = None,
        base: Decimal | None = None,
        tax: Decimal | None = None,
        withholding: Decimal | None = None,
        total: Decimal | None = None,
    ) -> Extraction:
        """Lo que imprimiría un programa: cada cuenta sobre los valores impresos anteriores."""
        amounts = tuple(line.amount for line in self.lines) if amounts is None else amounts
        base = sum(amounts, Decimal(0)) if base is None else base
        tax = self.tax_on(base) if tax is None else tax
        withholding = (
            self.share(base, self.withholding_rate) if withholding is None else withholding
        )
        guarantee = self.share(base, self.guarantee_rate)
        total = base + tax - withholding if total is None else total
        rate = None if self.rate is None else str(self.rate)
        return extraction(
            lines=tuple(
                ext_line(
                    f"Concepto {n}",
                    str(line.quantity),
                    str(line.price),
                    str(amount),
                    rate=rate,
                    discount=None if line.discount is None else str(line.discount),
                )
                for n, (line, amount) in enumerate(zip(self.lines, amounts, strict=True))
            ),
            rows=(vat_row(rate, str(base), str(tax)),),
            reverse_charge=self.rate is None,
            withholding=(
                None if self.withholding_rate is None else str(self.withholding_rate),
                None if self.withholding_rate is None else str(withholding),
            ),
            guarantee=(
                None if self.guarantee_rate is None else str(self.guarantee_rate),
                None if self.guarantee_rate is None else str(guarantee),
            ),
            total=str(total),
            amount_due=str(total - guarantee),
        )


lines_strategy = st.builds(
    Line,
    quantity=st.integers(1, 100_000).map(lambda n: Decimal(n).scaleb(-3)),
    price=st.integers(1, 1_000_000).map(lambda n: Decimal(n).scaleb(-2)),
    discount=st.none() | st.integers(1, 5000).map(lambda n: Decimal(n).scaleb(-2)),
)
docs = st.builds(
    Doc,
    lines=st.lists(lines_strategy, min_size=1, max_size=15).map(tuple),
    rate=st.sampled_from([Decimal(21), Decimal(10), Decimal(4), None]),
    withholding_rate=st.sampled_from([None, Decimal(1), Decimal(7), Decimal(15)]),
    guarantee_rate=st.sampled_from([None, Decimal(5)]),
)
taxed_docs = docs.filter(lambda doc: doc.rate is not None)
deltas = st.integers(-100_000, 100_000).filter(bool).map(lambda n: Decimal(n).scaleb(-2))


def _only(extracted: Extraction, code: Code, delta: Decimal) -> None:
    [reason] = arithmetic_reasons(extracted)
    assert reason.code is code
    assert reason.difference is not None
    assert reason.difference.amount == delta
    assert reason.printed is not None
    assert reason.expected is not None
    assert reason.printed - reason.expected == reason.difference


@given(docs)
def test_un_documento_coherente_no_tiene_motivos(doc: Doc) -> None:
    assert arithmetic_reasons(doc.printed()) == ()


@given(docs, deltas)
def test_un_total_erroneo_solo_rompe_el_total(doc: Doc, delta: Decimal) -> None:
    coherent = doc.printed()
    assert coherent.total.value is not None
    _only(doc.printed(total=coherent.total.value.amount + delta), Code.TOTAL_MISMATCH, delta)


@given(taxed_docs, deltas)
def test_una_cuota_erronea_solo_rompe_la_cuota(doc: Doc, delta: Decimal) -> None:
    # Como el error sembrado: el total suma la cuota impresa.
    tax = doc.tax_on(doc.line_sum) + delta
    assume(tax != doc.per_line_tax())
    _only(doc.printed(tax=tax), Code.VAT_MISMATCH, delta)


@given(docs.filter(lambda doc: len(doc.lines) > 1))
def test_una_base_que_no_suma_la_ultima_linea_solo_rompe_la_base(doc: Doc) -> None:
    # Como el error sembrado: cuota y total bien calculados sobre la base mala.
    # Una línea de 0,00 € (0,001 × 0,01) no cambia la suma: no hay error.
    assume(doc.lines[-1].amount != 0)
    base = doc.line_sum - doc.lines[-1].amount
    _only(doc.printed(base=base), Code.BASE_MISMATCH, -doc.lines[-1].amount)


@given(docs, deltas)
def test_una_linea_erronea_solo_rompe_la_linea(doc: Doc, delta: Decimal) -> None:
    first = doc.lines[0]
    printed = first.amount + delta
    if first.discount is not None:
        # El otro orden de redondeo también es correcto: no se puede sembrar ahí.
        gross = _round(first.quantity * first.price)
        assume(printed != gross - _round(gross * first.discount / 100))
    amounts = (printed, *(line.amount for line in doc.lines[1:]))
    _only(doc.printed(amounts=amounts), Code.LINE_MISMATCH, delta)


@given(docs.filter(lambda doc: doc.withholding_rate is not None), deltas)
def test_una_retencion_erronea_solo_rompe_la_retencion(doc: Doc, delta: Decimal) -> None:
    withholding = doc.share(doc.line_sum, doc.withholding_rate) + delta
    _only(doc.printed(withholding=withholding), Code.WITHHOLDING_MISMATCH, delta)
