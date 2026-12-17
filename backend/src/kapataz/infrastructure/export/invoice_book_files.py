"""InvoiceBookFiles: el libro de facturas en Excel o en CSV (RF-FA-09, D10, ``docs/08`` §11.2).

- **Los textos son dato.** Uno que empiece como una fórmula lleva un apóstrofo
  delante en los dos formatos; en Excel, además, todos se escriben como texto
  (``write_string``), nunca como fórmula ni como enlace.
- **Importes de ``Decimal``.** ``XlsxWriter`` escribe el número con las cifras del
  ``Decimal``, sin pasarlo a ``float``; en el CSV va con coma decimal. Son
  números: no pasan por la regla de los textos, aunque sean negativos.
- **Nada se calcula aquí.** Los totales llegan hechos y se escriben como valores,
  no como una suma de Excel: sumar la columna contaría dos veces lo que
  sustituye una rectificativa (ADR-017).
- **Fuera del bucle de eventos** y sin ficheros temporales.
"""

import asyncio
import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

import xlsxwriter

from kapataz.application.ports.invoice_book import (
    InvoiceBook,
    InvoiceBookEntry,
    InvoiceBookFormat,
    InvoiceBookTotals,
)
from kapataz.domain.billing.codes import CorrectionType

DEMO_ROW: Final = "Documento de demostración: datos inventados, sin validez fiscal"
SUBSTITUTION_NOTE: Final = (
    "Una rectificativa por sustitución suma al total solo la diferencia con lo que sustituye."
)
_MAX_CONCURRENT: Final = 2
# Con lo que Excel, LibreOffice y Google Sheets empiezan una fórmula (OWASP, «CSV injection»).
_FORMULA_STARTS: Final = ("=", "+", "-", "@", "\t", "\r")
_CORRECTIONS: Final = {
    CorrectionType.SUBSTITUTION: "Sustitución",
    CorrectionType.DIFFERENCE: "Diferencias",
}

type _Value = str | Decimal | date | None


@dataclass(frozen=True, slots=True)
class _Column:
    """``total`` es lo que va en esa columna en la fila de totales del Excel."""

    title: str
    width: int
    value: Callable[[InvoiceBookEntry], _Value]
    is_money: bool = False
    total: Callable[[InvoiceBookTotals], Decimal] | None = None


_COLUMNS: Final = (
    _Column("Número", 15, lambda e: str(e.number)),
    _Column("Fecha de expedición", 12, lambda e: e.issue_date),
    _Column("Fecha de operación", 12, lambda e: e.operation_date),
    _Column("Clase", 7, lambda e: e.invoice_type.value),
    _Column("NIF del cliente", 13, lambda e: e.customer_tax_id),
    _Column("Cliente", 30, lambda e: e.customer_name),
    _Column("Descripción", 40, lambda e: e.description),
    _Column("Base", 13, lambda e: e.base.amount, is_money=True, total=lambda t: t.base.amount),
    _Column("Tipo de IVA", 8, lambda e: None if e.tax_rate is None else e.tax_rate.percent),
    _Column("Cuota", 13, lambda e: e.tax.amount, is_money=True, total=lambda t: t.tax.amount),
    _Column("Inversión del sujeto pasivo", 12, lambda e: "Sí" if e.is_reverse_charge else "No"),
    _Column(
        "Retención (%)",
        10,
        lambda e: None if e.withholding_rate is None else e.withholding_rate.value,
    ),
    _Column(
        "Retención",
        13,
        lambda e: None if e.withholding_rate is None else e.withholding.amount,
        is_money=True,
        total=lambda t: t.withholding.amount,
    ),
    _Column("Total", 13, lambda e: e.total.amount, is_money=True, total=lambda t: t.total.amount),
    _Column("Rectifica a", 18, lambda e: ", ".join(str(number) for number in e.rectifies) or None),
    _Column(
        "Por sustitución o diferencias",
        14,
        lambda e: None if e.correction_type is None else _CORRECTIONS[e.correction_type],
    ),
    _Column(
        "Base rectificada",
        13,
        lambda e: None if e.rectified is None else e.rectified[0].amount,
        is_money=True,
    ),
    _Column(
        "Cuota rectificada",
        13,
        lambda e: None if e.rectified is None else e.rectified[1].amount,
        is_money=True,
    ),
)


class InvoiceBookFiles:
    def __init__(self) -> None:
        self._slots = asyncio.Semaphore(_MAX_CONCURRENT)

    async def write(self, book: InvoiceBook, wanted: InvoiceBookFormat) -> bytes:
        writer = _xlsx if wanted is InvoiceBookFormat.XLSX else _csv
        async with self._slots:
            return await asyncio.to_thread(writer, book)


def _safe(text: str) -> str:
    return f"'{text}" if text.startswith(_FORMULA_STARTS) else text


# ---------------------------------------------------------------- CSV


def _csv(book: InvoiceBook) -> bytes:
    """UTF-8 con BOM, «;» y coma decimal: lo que abre bien un Excel en español."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(column.title for column in _COLUMNS)
    for entry in book.entries:
        writer.writerow(_csv_text(column.value(entry)) for column in _COLUMNS)
    return buffer.getvalue().encode("utf-8-sig")


def _csv_text(value: _Value) -> str:
    match value:
        case None:
            return ""
        case Decimal():
            return f"{value:f}".replace(".", ",")
        case date():
            return f"{value:%d/%m/%Y}"
        case _:
            return _safe(value)


# ---------------------------------------------------------------- Excel


def _xlsx(book: InvoiceBook) -> bytes:
    buffer = io.BytesIO()
    workbook = xlsxwriter.Workbook(buffer, {"in_memory": True})
    # Sin la hora, la biblioteca pone la del sistema.
    workbook.set_properties({"title": "Facturas emitidas", "created": book.created_at})
    bold = workbook.add_format({"bold": True})
    heading = workbook.add_format(
        {"bold": True, "text_wrap": True, "valign": "top", "bg_color": "#FBEEE0"}
    )
    money = workbook.add_format({"num_format": "#,##0.00"})
    total = workbook.add_format({"bold": True, "num_format": "#,##0.00", "top": 1})
    day = workbook.add_format({"num_format": "dd/mm/yyyy"})
    sheet = workbook.add_worksheet("Facturas")

    row = 0
    if book.is_demo:
        sheet.write_string(row, 0, DEMO_ROW, bold)
        row += 1
    for index, column in enumerate(_COLUMNS):
        sheet.set_column(index, index, column.width)
        sheet.write_string(row, index, column.title, heading)
    sheet.freeze_panes(row + 1, 1)
    for entry in book.entries:
        row += 1
        for index, column in enumerate(_COLUMNS):
            match column.value(entry):
                case None:
                    pass
                case Decimal() as number:
                    sheet.write_number(row, index, number, money if column.is_money else None)
                case date() as moment:
                    sheet.write_datetime(row, index, moment, day)
                case text:
                    sheet.write_string(row, index, _safe(text))
    row += 1
    sheet.write_string(row, 0, "Total", bold)
    for index, column in enumerate(_COLUMNS):
        if column.total is not None:
            sheet.write_number(row, index, column.total(book.totals), total)
    if any(entry.correction_type is CorrectionType.SUBSTITUTION for entry in book.entries):
        sheet.write_string(row + 1, 0, SUBSTITUTION_NOTE)
    workbook.close()
    return buffer.getvalue()
