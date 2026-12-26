"""Dónde está impreso cada campo extraído, para resaltarlo en la revisión (RF-IN-06).

El modelo no devuelve posiciones: solo ve texto seudonimizado, sin cajas
(RN-11). Las cajas salen de las palabras que da el lector (la capa de texto de
pdfplumber o el TSV de Tesseract), buscando en ellas el valor ya restituido de
cada campo. Todo pasa en el servidor y no cambia ningún valor ni ninguna
confianza: solo añade ``FieldLocation`` a los campos que encuentra.

Es una ayuda para la vista, no una verificación. Por eso, ante la duda, no
pone caja: un campo sin posición se revisa igual, y una caja en el sitio
equivocado confunde más que ninguna. Reglas:

- **Textos** (nombres, NIF, domicilios, número, asunto, concepto): palabras seguidas
  cuyo texto compacto (sin tildes, mayúsculas, espacios ni signos) es el del
  valor; si el valor sigue en otra columna o en la línea de abajo, basta con
  el principio si cubre al menos el 60 % del valor o, en un texto largo, tres
  palabras y 20 caracteres. Primera aparición: la cabecera va antes que el pie.
- **Importes, fechas, cantidades y porcentajes:** una palabra con alguna de las
  formas impresas habituales del valor («1.234,56», «1234,56», «13/01/2025»,
  «13 de enero de 2025»...). Los porcentajes, con su «%» al lado.
- **Líneas:** el concepto, en orden de lectura después del de la línea
  anterior; cantidad, unidad, precio, descuento, importe y tipo, solo en la
  fila de la primera o de la última palabra del concepto (el importe es el
  último en orden de lectura).
- **Totales** (desglose, retenciones, total, líquido): la última aparición,
  porque van al final. El tipo de una fila del desglose se busca en la fila de
  su base o de su cuota.
- La inversión del sujeto pasivo es un sí o un no deducido: no tiene caja.
"""

import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import Enum, auto
from typing import Final

from kapataz.application.ports.pdf import DocumentText, TextWord
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.documents.extraction import (
    Extracted,
    ExtractedLine,
    ExtractedParty,
    ExtractedVatRow,
    Extraction,
    FieldLocation,
)
from kapataz.domain.documents.unit_price import UnitPrice

# Parte del valor que basta encontrar seguida cuando el resto está en otra columna.
MIN_PARTIAL_COVERAGE: Final = 0.6
# En un texto largo (el concepto de una línea que sigue debajo de los importes),
# basta un principio de tres palabras y 20 caracteres.
MIN_PARTIAL_WORDS: Final = 3
MIN_PARTIAL_CHARS: Final = 20
# Un valor de menos caracteres se busca entero en una palabra, nunca dentro de otra.
_MIN_CONTAINED_CHARS: Final = 4
_EDGE_PUNCTUATION: Final = "\"'«»“”‘’()[]{}<>.,;:¡!¿?€$*"
_PERCENT: Final = "%"
_MONTHS: Final = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


class _Prefer(Enum):
    FIRST = auto()
    LAST = auto()


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _compact(text: str) -> str:
    return "".join(char for char in _plain(text) if char.isalnum())


@dataclass(frozen=True, slots=True)
class _Token:
    order: int
    page: int
    word: TextWord
    compact: str
    # Sin tildes, en minúsculas y sin signos en los bordes: «(1.234,56€)» → «1.234,56».
    bare: str

    @property
    def middle(self) -> float:
        return (self.word.top + self.word.bottom) / 2


def _tokens(text: DocumentText) -> tuple[_Token, ...]:
    tokens: list[_Token] = []
    for page in text.pages:
        for word in page.words:
            bare = _plain(word.text).strip(_EDGE_PUNCTUATION + " ")
            tokens.append(_Token(len(tokens), page.number, word, _compact(word.text), bare))
    return tuple(tokens)


def _location(tokens: Sequence[_Token]) -> FieldLocation:
    page = tokens[0].page
    same_page = [token.word for token in tokens if token.page == page]
    return FieldLocation(
        page=page,
        x0=min(word.x0 for word in same_page),
        top=min(word.top for word in same_page),
        x1=max(word.x1 for word in same_page),
        bottom=max(word.bottom for word in same_page),
    )


# ------------------------------------------------------------------ formas impresas


def _decimal_forms(value: Decimal, *, places: Iterable[int]) -> set[str]:
    forms: set[str] = set()
    for digits in places:
        if digits < 0 or (digits == 0 and value != value.to_integral_value()):
            continue
        english = f"{value:,.{digits}f}"
        spanish = english.replace(",", " ").replace(".", ",").replace(" ", ".")
        forms |= {english, spanish, english.replace(",", ""), spanish.replace(".", "")}
    return forms


def _significant_places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def money_forms(value: Money) -> set[str]:
    """También con el signo cambiado: la retención se imprime a veces en negativo («-51,47»)."""
    forms = _decimal_forms(abs(value.amount), places=(2,))
    return forms | {f"{sign}{form}" for form in forms for sign in ("-", "−")}


def price_forms(value: UnitPrice) -> set[str]:
    """El precio de una unidad: con dos decimales, los que tenga («0,125») o cuatro («12,5000»)."""
    places = {max(2, _significant_places(value.value)), 4}
    forms = _decimal_forms(abs(value.value), places=places)
    return forms | {f"{sign}{form}" for form in forms for sign in ("-", "−")}


def number_forms(value: Decimal) -> set[str]:
    """Cantidades y porcentajes: «21», «21,00», «10,5», «10,50»..."""
    shortest = _significant_places(value)
    return _decimal_forms(value, places={shortest, max(shortest, 1), max(shortest, 2)})


def date_forms(value: date) -> set[str]:
    day, month, year = value.day, value.month, value.year
    forms = {value.isoformat()}
    for separator in "/-.":
        forms |= {
            f"{day:02d}{separator}{month:02d}{separator}{year}",
            f"{day}{separator}{month}{separator}{year}",
            f"{day:02d}{separator}{month:02d}{separator}{year % 100:02d}",
        }
    return forms


def _date_words(value: date) -> tuple[str, ...]:
    """«13 de enero de 2025», palabra a palabra y sin tildes."""
    return (str(value.day), "de", _MONTHS[value.month - 1], "de", str(value.year))


# ------------------------------------------------------------------ búsqueda


class _Finder:
    def __init__(self, tokens: tuple[_Token, ...]) -> None:
        self._tokens = tokens

    @property
    def empty(self) -> bool:
        return not self._tokens

    def text(
        self, value: str, *, prefer: _Prefer = _Prefer.FIRST, after: int = -1
    ) -> list[_Token] | None:
        target = _compact(value)
        if not target:
            return None
        full: list[list[_Token]] = []
        partial: list[list[_Token]] = []
        for start in range(after + 1, len(self._tokens)):
            match, complete = self._run(start, target)
            if match is None:
                continue
            if complete and prefer is _Prefer.FIRST:
                # Sin recorrer el resto: las líneas se buscan una tras otra.
                return match
            (full if complete else partial).append(match)
        if full:
            return full[0] if prefer is _Prefer.FIRST else full[-1]
        enough = [m for m in partial if _enough(m, target)]
        if not enough:
            return None
        best = max(_covered(m, target) for m in enough)
        return next(m for m in enough if _covered(m, target) == best)

    def _run(self, start: int, target: str) -> tuple[list[_Token] | None, bool]:
        first = self._tokens[start]
        if not first.compact:
            return None, False
        if len(target) >= _MIN_CONTAINED_CHARS and target in first.compact:
            # «NIF:39579038V» lleva el NIF dentro de la misma palabra.
            return [first], True
        if not target.startswith(first.compact):
            return None, False
        run, built = [first], first.compact
        for token in self._tokens[start + 1 :]:
            if token.page != first.page or not token.compact:
                break
            candidate = built + token.compact
            if not target.startswith(candidate):
                break
            run.append(token)
            built = candidate
            if built == target:
                return run, True
        return (run, built == target) if len(run) > 1 or built == target else (None, False)

    def forms(
        self,
        forms: set[str],
        *,
        prefer: _Prefer,
        percent: bool = False,
        within: Callable[[_Token], bool] | None = None,
        exclude: set[int] | None = None,
    ) -> list[_Token] | None:
        bare_forms = {_plain(form) for form in forms}
        hits: list[list[_Token]] = []
        for index, token in enumerate(self._tokens):
            if within is not None and not within(token):
                continue
            if exclude and token.order in exclude:
                continue
            hit = self._form_at(index, token, bare_forms, percent=percent)
            if hit is not None:
                hits.append(hit)
        if not hits:
            return None
        return hits[0] if prefer is _Prefer.FIRST else hits[-1]

    def _form_at(
        self, index: int, token: _Token, forms: set[str], *, percent: bool
    ) -> list[_Token] | None:
        if not percent:
            return [token] if token.bare in forms else None
        raw = _plain(token.word.text).strip(_EDGE_PUNCTUATION + " ")
        if raw.endswith(_PERCENT) and raw[:-1].strip() in forms:
            return [token]
        following = self._tokens[index + 1] if index + 1 < len(self._tokens) else None
        if (
            token.bare in forms
            and following is not None
            and following.page == token.page
            and following.bare == _PERCENT
        ):
            return [token, following]
        return None

    def words(self, words: Sequence[str], *, prefer: _Prefer) -> list[_Token] | None:
        """Una secuencia exacta de palabras («13 de enero de 2025»)."""
        hits = []
        for start in range(len(self._tokens) - len(words) + 1):
            window = self._tokens[start : start + len(words)]
            if all(t.page == window[0].page for t in window) and [t.bare for t in window] == list(
                words
            ):
                hits.append(list(window))
        if not hits:
            return None
        return hits[0] if prefer is _Prefer.FIRST else hits[-1]


def _covered(match: list[_Token], target: str) -> float:
    return sum(len(token.compact) for token in match) / len(target)


def _enough(match: list[_Token], target: str) -> bool:
    """El principio basta si cubre el 60 % o, en un texto largo, tres palabras y 20 caracteres."""
    if _covered(match, target) >= MIN_PARTIAL_COVERAGE:
        return True
    return (
        len(match) >= MIN_PARTIAL_WORDS
        and sum(len(token.compact) for token in match) >= MIN_PARTIAL_CHARS
    )


def _same_row(anchor: list[_Token]) -> Callable[[_Token], bool]:
    """En la fila de la primera o de la última palabra del ancla (un concepto partido en dos)."""
    first, last = anchor[0], anchor[-1]

    def within(token: _Token) -> bool:
        return any(
            token.page == edge.page and edge.word.top <= token.middle <= edge.word.bottom
            for edge in (first, last)
        )

    return within


# ------------------------------------------------------------------ campos


class _Locator:
    def __init__(self, text: DocumentText) -> None:
        self._find = _Finder(_tokens(text))

    @property
    def empty(self) -> bool:
        return self._find.empty

    def text(
        self, field: Extracted[str], *, after: int = -1
    ) -> tuple[Extracted[str], list[_Token] | None]:
        if field.value is None:
            return field, None
        match = self._find.text(field.value, after=after)
        if match is None:
            return field, None
        return replace(field, location=_location(match)), match

    def value[T](
        self,
        field: Extracted[T],
        *,
        prefer: _Prefer,
        within: Callable[[_Token], bool] | None = None,
        exclude: set[int] | None = None,
    ) -> tuple[Extracted[T], list[_Token] | None]:
        value = field.value
        match: list[_Token] | None = None
        if isinstance(value, Money):
            match = self._find.forms(
                money_forms(value), prefer=prefer, within=within, exclude=exclude
            )
        elif isinstance(value, UnitPrice):
            match = self._find.forms(
                price_forms(value), prefer=prefer, within=within, exclude=exclude
            )
        elif isinstance(value, Percentage):
            # Fuera de una fila, un número suelto es ambiguo: hace falta el «%».
            # Dentro de la fila de una línea o del desglose, el «%» suele ir
            # en la cabecera de la columna.
            match = self._find.forms(
                number_forms(value.value),
                prefer=prefer,
                percent=within is None,
                within=within,
                exclude=exclude,
            )
        elif isinstance(value, Quantity):
            match = self._find.forms(
                number_forms(value.value), prefer=prefer, within=within, exclude=exclude
            )
        elif isinstance(value, date):
            match = self._find.forms(date_forms(value), prefer=prefer) or self._find.words(
                _date_words(value), prefer=prefer
            )
        elif isinstance(value, str) and within is not None:
            # Unidad de una línea: palabra exacta en la fila, nunca dentro de otra.
            unit = _plain(value).strip(_EDGE_PUNCTUATION + " ")
            match = self._find.forms({unit}, prefer=prefer, within=within, exclude=exclude)
        if match is None:
            return field, None
        return replace(field, location=_location(match)), match

    def party(self, party: ExtractedParty) -> ExtractedParty:
        return ExtractedParty(
            name=self.text(party.name)[0],
            tax_id=self.text(party.tax_id)[0],
            address=self.text(party.address)[0],
        )

    def line(self, line: ExtractedLine, after: int) -> tuple[ExtractedLine, int]:
        concept, anchor = self.text(line.concept, after=after)
        if anchor is None:
            return line, after
        within = _same_row(anchor)
        used = {token.order for token in anchor}

        def located[T](field: Extracted[T], prefer: _Prefer) -> Extracted[T]:
            result, match = self.value(field, prefer=prefer, within=within, exclude=used)
            if match is not None:
                used.update(token.order for token in match)
            return result

        reference = line.item_reference
        if reference is not None:
            reference = located(reference, _Prefer.FIRST)
        amount = located(line.amount, _Prefer.LAST)
        unit_price = located(line.unit_price, _Prefer.FIRST)
        quantity = located(line.quantity, _Prefer.FIRST)
        unit = located(line.unit, _Prefer.FIRST)
        discount = located(line.discount, _Prefer.FIRST)
        vat_rate = located(line.vat_rate, _Prefer.FIRST)
        return (
            ExtractedLine(
                concept=concept,
                quantity=quantity,
                unit=unit,
                unit_price=unit_price,
                discount=discount,
                amount=amount,
                vat_rate=vat_rate,
                item_reference=reference,
            ),
            anchor[-1].order,
        )

    def vat_row(self, row: ExtractedVatRow) -> ExtractedVatRow:
        base, base_match = self.value(row.base, prefer=_Prefer.LAST)
        amount, amount_match = self.value(row.amount, prefer=_Prefer.LAST)
        rate = row.rate
        used = {token.order for match in (base_match, amount_match) if match for token in match}
        for anchor in (base_match, amount_match):
            if anchor is not None and rate.location is None:
                rate, _ = self.value(
                    row.rate, prefer=_Prefer.LAST, within=_same_row(anchor), exclude=used
                )
        if rate.location is None:
            rate, _ = self.value(row.rate, prefer=_Prefer.LAST)
        return ExtractedVatRow(rate=rate, base=base, amount=amount)


def locate_fields(extraction: Extraction, text: DocumentText) -> Extraction:
    """La misma extracción con la posición de los campos que se encuentran en el texto leído."""
    locator = _Locator(text)
    if locator.empty:
        return extraction
    lines: list[ExtractedLine] = []
    cursor = -1
    for line in extraction.lines:
        located, cursor = locator.line(line, cursor)
        lines.append(located)
    number = locator.text(extraction.number)[0]
    # El asunto, sin leer (None), no tiene caja que buscar. Va detrás de su
    # etiqueta («Obra:»), que no forma parte del valor: se busca como un texto
    # más, y si sigue en el renglón de abajo basta con el principio.
    subject = None if extraction.subject is None else locator.text(extraction.subject)[0]

    def single[T](field: Extracted[T], prefer: _Prefer) -> Extracted[T]:
        return locator.value(field, prefer=prefer)[0]

    def share(
        rate: Extracted[Percentage], amount: Extracted[Money]
    ) -> tuple[Extracted[Percentage], Extracted[Money]]:
        located_amount, match = locator.value(amount, prefer=_Prefer.LAST)
        located_rate = rate
        if match is not None:
            located_rate, _ = locator.value(
                rate,
                prefer=_Prefer.LAST,
                within=_same_row(match),
                exclude={token.order for token in match},
            )
        if located_rate.location is None:
            located_rate = single(rate, _Prefer.LAST)
        return located_rate, located_amount

    withholding_rate, withholding_amount = share(
        extraction.withholding_rate, extraction.withholding_amount
    )
    guarantee_rate, guarantee_amount = share(extraction.guarantee_rate, extraction.guarantee_amount)
    return replace(
        extraction,
        issuer=locator.party(extraction.issuer),
        customer=locator.party(extraction.customer),
        number=number,
        subject=subject,
        issue_date=single(extraction.issue_date, _Prefer.FIRST),
        valid_until=single(extraction.valid_until, _Prefer.FIRST),
        due_date=single(extraction.due_date, _Prefer.FIRST),
        lines=tuple(lines),
        vat_breakdown=tuple(locator.vat_row(row) for row in extraction.vat_breakdown),
        withholding_rate=withholding_rate,
        withholding_amount=withholding_amount,
        guarantee_rate=guarantee_rate,
        guarantee_amount=guarantee_amount,
        total=single(extraction.total, _Prefer.LAST),
        amount_due=single(extraction.amount_due, _Prefer.LAST),
    )
