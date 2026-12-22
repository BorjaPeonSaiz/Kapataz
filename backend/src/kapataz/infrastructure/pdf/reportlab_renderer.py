"""ReportLabRenderer: el PDF de un presupuesto o una factura (``docs/07`` §10, ``docs/08`` §11).

- **Sin cálculos:** imprime lo que trae el ``CommercialDocument`` (RN-02).
- **Los textos son dato:** se dibujan con el lienzo, letra a letra. No se usa
  ``Paragraph``, que interpreta etiquetas (``<img src=…>`` leería ficheros o
  pediría una URL desde el servidor).
- **En dos pasos:** primero se reparte el contenido en páginas (``_Pages``,
  una lista de trazos por página) y después se dibuja, cuando ya se sabe
  cuántas hay («Página 1 de 3»).
- **Fuentes incrustadas:** Inter y Poppins de ``fonts/`` (SIL OFL 1.1), las de
  la app, con cifras tabulares (``tools/build_pdf_fonts.py``).
- **Sitio del QR:** la primera página de una factura deja libres 40 × 40 mm al
  pie, sin dibujar nada en ellos, hasta VERI*FACTU (Bloque 12).
- **Fuera del bucle de eventos:** maquetar es CPU; va en un hilo, dos a la vez
  como mucho.
"""

import asyncio
import io
import threading
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final, Literal

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from kapataz.application.ports.pdf_render import (
    CommercialDocument,
    CommercialDocumentKind,
    DocumentLine,
    DocumentParty,
    PdfRenderError,
)
from kapataz.domain.money_format import format_decimal, format_euros

_FONTS: Final = Path(__file__).parent / "fonts"
REGULAR: Final = "Inter-Regular"
SEMIBOLD: Final = "Inter-SemiBold"
BOLD: Final = "Inter-Bold"
TITLE_SEMIBOLD: Final = "Poppins-SemiBold"
TITLE_BOLD: Final = "Poppins-Bold"
_FONT_NAMES: Final = (REGULAR, SEMIBOLD, BOLD, TITLE_SEMIBOLD, TITLE_BOLD)
# Poppins cubre menos letras que Inter: un nombre con otras se escribe en Inter.
_FALLBACK: Final = {TITLE_SEMIBOLD: SEMIBOLD, TITLE_BOLD: BOLD}

_TEXT: Final = "#3A2E28"
_MUTED: Final = "#6B5D54"
_PRIMARY: Final = "#B04E24"
_CREAM: Final = "#FBEEE0"
_HAIRLINE: Final = "#EADDCF"
_MARK: Final = "#7A4A00"
_MARK_ALPHA: Final = 0.16

_WIDTH, _HEIGHT = A4
_LEFT: Final = 20 * mm
_RIGHT: Final = _WIDTH - 20 * mm
_TOP: Final = _HEIGHT - 18 * mm
_BOTTOM: Final = 20 * mm
_USABLE: Final = _RIGHT - _LEFT
_PAD: Final = 1.5 * mm
_ROW_AIR: Final = 3 * mm
_LEADING: Final = 1.22
_THIN_SPACE: Final = "\N{THIN SPACE}"
_MIN_SIZE: Final = 5.0
# Pie de la primera página de una factura: 40 mm del QR y 2 de aire.
_QR_ROOM: Final = 42 * mm

_MAX_CONCURRENT: Final = 2
# Filas que acompañan siempre a los totales (docs/07 §10.3).
_ROWS_WITH_TOTALS: Final = 2
# Una condición no deja el rótulo solo al final de una página.
_LINES_WITH_HEADING: Final = 2

type _Align = Literal["left", "right", "center"]
type _Op = Callable[[Canvas], None]

_KIND_LABELS: Final = {
    CommercialDocumentKind.QUOTE: "PRESUPUESTO",
    CommercialDocumentKind.INVOICE: "FACTURA",
    CommercialDocumentKind.CORRECTIVE_INVOICE: "FACTURA RECTIFICATIVA",
}
_KIND_TITLES: Final = {
    CommercialDocumentKind.QUOTE: "Presupuesto",
    CommercialDocumentKind.INVOICE: "Factura",
    CommercialDocumentKind.CORRECTIVE_INVOICE: "Factura rectificativa",
}
DEMO_MARK: Final = "Documento de demostración"
DRAFT_MARK: Final = "BORRADOR"
UNNUMBERED: Final = "Sin número hasta que se emita"

_fonts_lock = threading.Lock()


def _register_fonts() -> None:
    """Las fuentes son globales en ReportLab: se registran una vez por proceso."""
    with _fonts_lock:
        registered = set(pdfmetrics.getRegisteredFontNames())
        for name in _FONT_NAMES:
            if name not in registered:
                pdfmetrics.registerFont(TTFont(name, str(_FONTS / f"{name}.ttf")))


class ReportLabRenderer:
    def __init__(self) -> None:
        _register_fonts()
        self._slots = asyncio.Semaphore(_MAX_CONCURRENT)

    async def render(self, document: CommercialDocument) -> bytes:
        async with self._slots:
            return await asyncio.to_thread(self._render, document)

    @staticmethod
    def _render(document: CommercialDocument) -> bytes:
        try:
            return _draw(document)
        except Exception as error:  # noqa: BLE001 - se traduce al error del puerto
            # El mensaje de ReportLab puede llevar un texto del documento (ADR-015):
            # solo sale la clase del error, sin encadenar el original.
            msg = f"No se ha podido generar el PDF ({type(error).__name__})."
            raise PdfRenderError(msg) from None


# ---------------------------------------------------------------- texto


def _glyphs(font: str) -> dict[int, object]:
    registered = pdfmetrics.getFont(font)
    if not isinstance(registered, TTFont):  # pragma: no cover - las de _FONT_NAMES lo son
        raise TypeError(font)
    glyphs: dict[int, object] = registered.face.charToGlyph
    return glyphs


def _clean(text: str, font: str) -> tuple[str, str]:
    """El texto y la fuente con los que se puede escribir.

    Compone las tildes sueltas, quita los caracteres invisibles y cambia por
    «?» lo que la fuente no tiene (un emoji, otro alfabeto).
    """
    composed = "".join(
        char
        for char in unicodedata.normalize("NFC", text)
        if unicodedata.category(char) not in {"Cc", "Cf", "Mn"}
    )
    available = _glyphs(font)
    if font in _FALLBACK and any(ord(char) not in available for char in composed):
        return _clean(composed, _FALLBACK[font])
    return "".join(char if ord(char) in available else "?" for char in composed), font


def _width(text: str, font: str, size: float) -> float:
    return float(pdfmetrics.stringWidth(text, font, size))


def _wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """Parte ``text`` en líneas que caben en ``width``; una palabra más ancha se corta.

    Una pasada por el texto: ReportLab no aplica kerning, así que el ancho de
    una línea es la suma de los de sus letras. Medir cada prefijo haría que un
    concepto de mil letras sin espacios tardase segundos.
    """
    space = _width(" ", font, size)
    lines: list[str] = []
    current, used = "", 0.0
    for word in text.split():
        length = _width(word, font, size)
        if current and used + space + length <= width:
            current, used = f"{current} {word}", used + space + length
            continue
        if current:
            lines.append(current)
        current, used = word, length
        if length > width:
            *whole, current = _chop(word, font, size, width)
            lines.extend(whole)
            used = _width(current, font, size)
    if current:
        lines.append(current)
    return lines or [""]


def _chop(word: str, font: str, size: float, width: float) -> list[str]:
    """Los trozos de una palabra que no cabe entera, cada uno de ``width`` como mucho."""
    widths = {char: _width(char, font, size) for char in set(word)}
    pieces: list[str] = []
    start, used = 0, 0.0
    for index, char in enumerate(word):
        if used + widths[char] > width and index > start:
            pieces.append(word[start:index])
            start, used = index, 0.0
        used += widths[char]
    return [*pieces, word[start:]]


def _date(value: date) -> str:
    return f"{value:%d/%m/%Y}"


def _percent(value: str) -> str:
    return f"{value}{_THIN_SPACE}%"


# ---------------------------------------------------------------- páginas


class _Pages:
    """Los trazos de cada página y la altura a la que va el siguiente (desde abajo)."""

    def __init__(self, *, first_page_foot: float = 0) -> None:
        self.pages: list[list[_Op]] = [[]]
        self.y = _TOP
        self._first_page_foot = first_page_foot

    def new_page(self) -> None:
        self.pages.append([])
        self.y = _TOP

    @property
    def bottom(self) -> float:
        return _BOTTOM + (self._first_page_foot if len(self.pages) == 1 else 0)

    @property
    def room(self) -> float:
        return self.y - self.bottom

    def flow(self, lines: Iterable[str], size: float, step: float) -> None:
        """Líneas de texto seguidas, que pasan de página si hace falta."""
        for line in lines:
            if self.room < step:
                self.new_page()
            self.y -= step
            self.text(_LEFT, self.y, line, REGULAR, size)

    def add(self, op: _Op) -> None:
        self.pages[-1].append(op)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        font: str = REGULAR,
        size: float = 9.5,
        *,
        color: str = _TEXT,
        align: _Align = "left",
        max_width: float | None = None,
    ) -> None:
        """Una línea de texto. Con ``max_width``, la letra se reduce hasta que cabe."""
        clean, used = _clean(value, font)
        if max_width is not None:
            width = _width(clean, used, size)
            if width > max_width:
                size = max(_MIN_SIZE, size * max_width / width)
        self.add(_text_op(x, y, clean, used, size, color, align))

    def rule(self, y: float, width: float, color: str, *, left: float = _LEFT) -> None:
        def op(canvas: Canvas) -> None:
            canvas.setStrokeColor(HexColor(color))
            canvas.setLineWidth(width)
            canvas.line(left, y, _RIGHT, y)

        self.add(op)

    def band(self, x: float, y: float, width: float, height: float, color: str) -> None:
        def op(canvas: Canvas) -> None:
            canvas.setFillColor(HexColor(color))
            canvas.rect(x, y, width, height, stroke=0, fill=1)

        self.add(op)


def _text_op(
    x: float, y: float, value: str, font: str, size: float, color: str, align: _Align
) -> _Op:
    def op(canvas: Canvas) -> None:
        canvas.setFillColor(HexColor(color))
        canvas.setFont(font, size)
        if align == "right":
            canvas.drawRightString(x, y, value)
        elif align == "center":
            canvas.drawCentredString(x, y, value)
        else:
            canvas.drawString(x, y, value)

    return op


# ---------------------------------------------------------------- documento


def _draw(document: CommercialDocument) -> bytes:
    is_quote = document.kind is CommercialDocumentKind.QUOTE
    pages = _Pages(first_page_foot=0 if is_quote else _QR_ROOM)
    _header(pages, document)
    _parties(pages, document)
    _subject(pages, document)
    _correction(pages, document)
    _lines_and_totals(pages, document)
    _conditions(pages, document)

    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4, pageCompression=1, lang="es-ES")
    canvas.setTitle(f"{_KIND_TITLES[document.kind]} {document.number or '(borrador)'}")
    canvas.setAuthor("" if document.issuer is None else document.issuer.name)
    canvas.setSubject("")
    canvas.setCreator("Kapataz")
    for index, ops in enumerate(pages.pages, start=1):
        for op in ops:
            op(canvas)
        _footer(canvas, document, index, len(pages.pages))
        _marks(canvas, document)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def _header(pages: _Pages, document: CommercialDocument) -> None:
    top = pages.y
    left_bottom = _letterhead(pages, document, top)

    y = top - 20 * 0.75
    is_quote = document.kind is CommercialDocumentKind.QUOTE
    label = _KIND_LABELS[document.kind]
    pages.text(_RIGHT, y, label, TITLE_BOLD, 20, align="right", max_width=85 * mm)
    if document.phase is not None:
        y -= 14
        pages.text(_RIGHT, y, document.phase, REGULAR, 9.5, align="right")
    y -= 20
    if document.number is None:
        pages.text(_RIGHT, y, UNNUMBERED, REGULAR, 9.5, align="right")
    else:
        pages.text(_RIGHT, y, document.number, SEMIBOLD, 12, align="right")
    if document.version is not None and document.version > 1:
        y -= 14
        pages.text(_RIGHT, y, f"Versión {document.version}", REGULAR, 9.5, align="right")
    dates = [("Fecha" if is_quote else "Fecha de expedición", document.issue_date)]
    if document.operation_date is not None:
        dates.append(("Fecha de operación", document.operation_date))
    if document.valid_until is not None:
        dates.append(("Válido hasta", document.valid_until))
    if document.due_date is not None:
        dates.append(("Vencimiento", document.due_date))
    y -= 3
    for name, value in dates:
        y -= 13
        pages.text(_RIGHT, y, f"{name}: {_date(value)}", REGULAR, 9.5, align="right")

    rule = min(y, left_bottom) - 5 * mm
    # El filete oscuro distingue el documento fiscal (docs/07 §10.7).
    pages.rule(rule, 1.5, _PRIMARY if is_quote else _TEXT)
    pages.y = rule - 8 * mm


def _letterhead(pages: _Pages, document: CommercialDocument, top: float) -> float:
    """El logotipo o, sin él, el nombre del profesional. Devuelve dónde acaba."""
    if document.logo_png is not None:
        image = ImageReader(io.BytesIO(document.logo_png))
        width, height = image.getSize()
        scale = min(45 * mm / width, 18 * mm / height)
        bottom = top - height * scale

        def op(canvas: Canvas) -> None:
            canvas.drawImage(image, _LEFT, bottom, width * scale, height * scale, mask="auto")

        pages.add(op)
        return bottom
    if document.issuer is None:
        return top
    name = document.issuer.trade_name or document.issuer.name
    clean, font = _clean(name, TITLE_BOLD)
    y = top - 16 * 0.75
    for line in _wrap(clean, font, 16, 80 * mm):
        pages.text(_LEFT, y, line, font, 16)
        y -= 16 * _LEADING
    return y + 16 * _LEADING


def _parties(pages: _Pages, document: CommercialDocument) -> None:
    top = pages.y
    bottoms = [top]
    columns: list[tuple[str, DocumentParty, float]] = [
        ("PARA", document.recipient, _LEFT + 90 * mm)
    ]
    if document.issuer is not None:
        columns.insert(0, ("DE", document.issuer, _LEFT))
    for label, party, x in columns:
        y = top - 8
        pages.text(x, y, label, SEMIBOLD, 8, color=_PRIMARY)
        y -= 4
        contact = " · ".join(value for value in (party.phone, party.email) if value)
        details = (
            (party.name, SEMIBOLD),
            (f"NIF {party.tax_id}" if party.tax_id else None, REGULAR),
            (party.address, REGULAR),
            (contact or None, REGULAR),
        )
        for value, font in details:
            if value is None:
                continue
            clean, used = _clean(value, font)
            for line in _wrap(clean, used, 9.5, 80 * mm):
                y -= 9.5 * 1.35
                pages.text(x, y, line, used, 9.5)
        bottoms.append(y)
    pages.y = min(bottoms) - 8 * mm


def _subject(pages: _Pages, document: CommercialDocument) -> None:
    if document.subject is None:
        return
    is_quote = document.kind is CommercialDocumentKind.QUOTE
    label = "Asunto" if is_quote else "Descripción de la operación"
    y = pages.y - 8
    pages.text(_LEFT, y, label, SEMIBOLD, 8, color=_PRIMARY)
    y -= 4
    clean, font = _clean(document.subject, TITLE_SEMIBOLD)
    for line in _wrap(clean, font, 12, _USABLE):
        y -= 12 * 1.3
        pages.text(_LEFT, y, line, font, 12)
    pages.y = y - 6 * mm


def _correction(pages: _Pages, document: CommercialDocument) -> None:
    correction = document.correction
    if correction is None:
        return
    cited = ", ".join(f"{number} de {_date(day)}" for number, day in correction.rectified)
    several = len(correction.rectified) > 1
    if correction.replaced is None:
        kind = "Rectificación por diferencias: los importes son lo que cambia."
        amounts: tuple[str, ...] = ()
    else:
        base, tax = correction.replaced
        kind = "Rectificación por sustitución: los importes son los correctos."
        amounts = (
            f"Base rectificada: {format_euros(base)}. Cuota rectificada: {format_euros(tax)}.",
        )
    paragraphs = (
        f"{'Facturas' if several else 'Factura'} {cited}",
        f"Motivo: {correction.reason}",
        kind,
        *amounts,
    )
    pages.y -= 8
    pages.text(_LEFT, pages.y, "Rectifica", SEMIBOLD, 8, color=_PRIMARY)
    pages.y -= 2
    pages.flow(_wrapped(paragraphs, 9.5), 9.5, 9.5 * 1.35)
    pages.y -= 6 * mm


def _wrapped(paragraphs: Iterable[str], size: float) -> list[str]:
    return [
        line
        for paragraph in paragraphs
        for line in _wrap(_clean(paragraph, REGULAR)[0], REGULAR, size, _USABLE)
    ]


# ---------------------------------------------------------------- tabla


@dataclass(frozen=True, slots=True)
class _Column:
    title: str
    left: float
    width: float
    align: _Align

    @property
    def anchor(self) -> float:
        return self.left + (self.width - _PAD if self.align == "right" else _PAD)

    @property
    def inner(self) -> float:
        return self.width - 2 * _PAD


@dataclass(frozen=True, slots=True)
class _Row:
    cells: tuple[tuple[str, ...], ...]
    height: float


_HEAD_HEIGHT: Final = 7 * mm
_LINE_STEP: Final = 9.5 * _LEADING


def _columns(lines: Iterable[DocumentLine]) -> tuple[_Column, ...]:
    """Las columnas, en milímetros. «Dto.» solo si alguna línea tiene descuento."""
    discounted = any(line.discount is not None for line in lines)
    specs: list[tuple[str, int, _Align]] = [
        ("Concepto", 66 if discounted else 82, "left"),
        ("Cant.", 16, "right"),
        ("Ud.", 14, "left"),
        ("Precio", 26, "right"),
        ("Importe", 32, "right"),
    ]
    if discounted:
        specs.insert(4, ("Dto.", 16, "right"))
    columns = []
    left = _LEFT
    for title, width, align in specs:
        columns.append(_Column(title, left, width * mm, align))
        left += width * mm
    return tuple(columns)


def _row(line: DocumentLine, columns: Sequence[_Column]) -> _Row:
    values = {
        "Concepto": line.description,
        "Cant.": format_decimal(line.quantity.value),
        "Ud.": line.unit or "",
        "Precio": "sin precio" if line.unit_price is None else format_euros(line.unit_price),
        "Dto.": "" if line.discount is None else _percent(format_decimal(line.discount.value)),
        "Importe": "—" if line.amount is None else format_euros(line.amount),
    }
    cells = []
    for column in columns:
        clean, font = _clean(values[column.title], REGULAR)
        wraps = column.align == "left"
        cells.append(tuple(_wrap(clean, font, 9.5, column.inner)) if wraps else (clean,))
    return _Row(tuple(cells), max(map(len, cells)) * _LINE_STEP + _ROW_AIR)


def _paginate(rows: Sequence[_Row], first: float, full: float, totals: float) -> list[list[_Row]]:
    """Qué filas van en cada página, con la primera lista en la página actual.

    ``first`` y ``full`` son el alto para filas (sin la cabecera) en la página
    actual y en una entera. Una fila no se parte, y los totales van al menos
    con las dos últimas filas: si no caben, esas filas pasan con ellos.
    """
    pages: list[list[_Row]] = [[]]
    room = first
    for row in rows:
        if row.height > room and (pages[-1] or len(pages) == 1):
            pages.append([])
            room = full
        pages[-1].append(row)
        room -= row.height
    if totals <= room and len(pages[-1]) >= min(_ROWS_WITH_TOTALS, len(rows)):
        return pages
    for count in range(min(_ROWS_WITH_TOTALS, len(rows)), 0, -1):
        tail = list(rows[-count:])
        if sum(row.height for row in tail) + totals > full:
            continue
        left = count
        while left:
            taken = min(left, len(pages[-1]))
            del pages[-1][len(pages[-1]) - taken :]
            left -= taken
            if not pages[-1] and len(pages) > 1:
                pages.pop()
        return [*pages, tail]
    return [*pages, []]


def _lines_and_totals(pages: _Pages, document: CommercialDocument) -> None:
    columns = _columns(document.lines)
    rows = [_row(line, columns) for line in document.lines]
    block = _totals_block(document)
    full = _TOP - _BOTTOM - _HEAD_HEIGHT
    split = _paginate(rows, pages.room - _HEAD_HEIGHT, full, block.height)
    for index, chunk in enumerate(split):
        if index:
            pages.new_page()
        if chunk:
            _table(pages, columns, chunk)
    block.draw(pages)


def _table(pages: _Pages, columns: Sequence[_Column], rows: Sequence[_Row]) -> None:
    bottom = pages.y - _HEAD_HEIGHT
    pages.band(_LEFT, bottom, _USABLE, _HEAD_HEIGHT, _CREAM)
    for column in columns:
        pages.text(column.anchor, bottom + 2.4 * mm, column.title, SEMIBOLD, 9, align=column.align)
    y = bottom
    for row in rows:
        baseline = y - _ROW_AIR / 2 - 9.5 * 0.82
        for column, cell in zip(columns, row.cells, strict=True):
            for number, line in enumerate(cell):
                pages.text(
                    column.anchor,
                    baseline - number * _LINE_STEP,
                    line,
                    align=column.align,
                    max_width=column.inner,
                )
        y -= row.height
        pages.rule(y, 0.5, _HAIRLINE)
    pages.y = y


# ---------------------------------------------------------------- totales


@dataclass(frozen=True, slots=True)
class _TotalsBlock:
    rows: tuple[tuple[str, str], ...]
    grand: tuple[str, str]
    after: tuple[tuple[str, str], ...]
    due: tuple[str, str] | None
    notes: tuple[str, ...]

    _WIDTH = 75 * mm
    _STEP = 15.0
    _GRAND = 32.0

    @property
    def height(self) -> float:
        notes = len(self.notes) * 8.5 * 1.35
        due = 0 if self.due is None else self._GRAND
        return 5 * mm + (len(self.rows) + len(self.after)) * self._STEP + 15 * mm + due + notes

    def draw(self, pages: _Pages) -> None:
        y = pages.y - 5 * mm
        for row in self.rows:
            y = self._line(pages, y, row)
        y = self._grand(pages, y, self.grand)
        for row in self.after:
            y = self._line(pages, y, row)
        if self.due is not None:
            y = self._grand(pages, y, self.due)
        for note in self.notes:
            y -= 8.5 * 1.35
            pages.text(_RIGHT, y, note, REGULAR, 8.5, color=_MUTED, align="right")
        pages.y = y - 4 * mm

    def _grand(self, pages: _Pages, y: float, row: tuple[str, str]) -> float:
        left = _RIGHT - self._WIDTH
        y -= 7
        pages.rule(y, 1, _TEXT, left=left)
        y -= 20
        label, amount = row
        pages.text(left, y, label, BOLD, 14, max_width=34 * mm)
        pages.text(
            _RIGHT - _PAD, y, amount, BOLD, 14, align="right", max_width=self._WIDTH - 36 * mm
        )
        return y - 5

    def _line(self, pages: _Pages, y: float, row: tuple[str, str]) -> float:
        y -= self._STEP
        label, amount = row
        left = _RIGHT - self._WIDTH
        amount_width = min(_width(amount, REGULAR, 9.5), 29 * mm)
        pages.text(left, y, label, max_width=self._WIDTH - amount_width - 2 * _PAD)
        pages.text(_RIGHT - _PAD, y, amount, align="right", max_width=amount_width)
        return y


def _totals_block(document: CommercialDocument) -> _TotalsBlock:
    rows = [("Base imponible", format_euros(document.base))]
    for row in document.tax_rows:
        label = (
            "Cuota de IVA"
            if row.rate is None
            else f"IVA {_percent(format_decimal(row.rate.percent))} sobre {format_euros(row.base)}"
        )
        rows.append((label, format_euros(row.tax)))
    if document.vat_pending or document.total is None:
        rows.append(("IVA", "por determinar"))
        grand = ("Total sin IVA", format_euros(document.base))
    else:
        grand = ("Total", format_euros(document.total))
    after = []
    if (withholding := document.withholding) is not None:
        rate = _percent(format_decimal(withholding.rate.value))
        after.append((f"Retención IRPF {rate}", format_euros(-withholding.amount)))
    if (guarantee := document.guarantee) is not None:
        rate = _percent(format_decimal(guarantee.rate.value))
        label = f"Garantía {rate}, hasta el {_date(guarantee.due_date)}"
        after.append((label, format_euros(-guarantee.amount)))
    due = None
    if document.amount_due is not None:
        # Una rectificativa no dice «a pagar»: puede haberse cobrado ya, o restar.
        corrective = document.kind is CommercialDocumentKind.CORRECTIVE_INVOICE
        label = "Total menos retención" if corrective else "A pagar ahora"
        due = (label, format_euros(document.amount_due))
    notes = tuple(_wrapped((*document.totals_notes, *document.legal_mentions), 8.5))
    return _TotalsBlock(tuple(rows), grand, tuple(after), due, notes)


# ---------------------------------------------------------------- condiciones


def _conditions(pages: _Pages, document: CommercialDocument) -> None:
    """Las condiciones de un presupuesto o cómo se paga una factura."""
    is_quote = document.kind is CommercialDocumentKind.QUOTE
    paragraphs = [] if document.conditions is None else document.conditions.split("\n")
    if not is_quote and document.due_date is not None:
        paragraphs.append(f"Vencimiento: {_date(document.due_date)}")
    if document.iban is not None:
        paragraphs.append(f"Cuenta de ingreso: {document.iban}")
    paragraphs.extend(document.payment_notes)
    if is_quote and document.valid_until is not None:
        paragraphs.append(f"Este presupuesto es válido hasta el {_date(document.valid_until)}.")
    if not paragraphs:
        return
    step = 8.5 * 1.4
    lines = _wrapped(paragraphs, 8.5)
    heading = 6 * mm + 9
    if pages.room < heading + min(_LINES_WITH_HEADING, len(lines)) * step:
        pages.new_page()
        pages.y += 6 * mm
    pages.y -= heading
    pages.text(_LEFT, pages.y, "Condiciones" if is_quote else "Pago", SEMIBOLD, 9)
    pages.flow(lines, 8.5, step)


# ---------------------------------------------------------------- pie y marcas


def _footer(canvas: Canvas, document: CommercialDocument, page: int, total: int) -> None:
    parts = []
    if document.issuer is not None:
        parts.append(document.issuer.name)
        if document.issuer.tax_id:
            parts.append(f"NIF {document.issuer.tax_id}")
    parts.append(document.number or "Borrador de factura")
    if document.version is not None and document.version > 1:
        parts.append(f"versión {document.version}")
    parts.append(f"Página {page} de {total}")
    canvas.setStrokeColor(HexColor(_HAIRLINE))
    canvas.setLineWidth(0.5)
    canvas.line(_LEFT, 17 * mm, _RIGHT, 17 * mm)
    text, font = _clean(" · ".join(parts), REGULAR)
    width = _width(text, font, 8)
    size = 8 if width <= _USABLE else max(_MIN_SIZE, 8 * _USABLE / width)
    _text_op(_LEFT, 13 * mm, text, font, size, _MUTED, "left")(canvas)
    if document.is_demo:
        canvas.setFillColor(HexColor(_CREAM))
        canvas.rect(0, 2.5 * mm, _WIDTH, 8 * mm, stroke=0, fill=1)
        _text_op(_WIDTH / 2, 5.5 * mm, DEMO_MARK, SEMIBOLD, 9, _TEXT, "center")(canvas)


def _marks(canvas: Canvas, document: CommercialDocument) -> None:
    """Marcas en diagonal, sobre el contenido (``docs/07`` §10.5)."""
    center = (_WIDTH / 2, _HEIGHT / 2)
    if document.is_draft:
        _diagonal(canvas, DRAFT_MARK, TITLE_BOLD, 96, center)
    if document.is_demo:
        # Paralela a BORRADOR y lo más abajo y a la derecha que cabe entera: a unos
        # 60 mm de ella. A los 70 de docs/07 se saldría del papel.
        half = _width(DEMO_MARK, TITLE_SEMIBOLD, 40) / 2 / 2**0.5 + 8 * mm
        _diagonal(canvas, DEMO_MARK, TITLE_SEMIBOLD, 40, (_WIDTH - half, 10.5 * mm + half))


def _diagonal(
    canvas: Canvas, text: str, font: str, size: float, center: tuple[float, float]
) -> None:
    canvas.saveState()
    canvas.translate(*center)
    canvas.rotate(45)
    canvas.setFillColor(HexColor(_MARK))
    canvas.setFillAlpha(_MARK_ALPHA)
    canvas.setFont(font, size)
    canvas.drawCentredString(0, -size * 0.35, text)
    canvas.restoreState()
