"""InvoiceBookFiles: el Excel y el CSV del libro, leídos de vuelta (RF-FA-09, D10)."""

import asyncio
import csv
import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.invoice_book import (
    InvoiceBook,
    InvoiceBookEntry,
    InvoiceBookFormat,
    InvoiceBookTotals,
)
from kapataz.domain.billing.codes import CorrectionType, InvoiceType
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.tax import TaxRate
from kapataz.infrastructure.export.invoice_book_files import (
    DEMO_ROW,
    SUBSTITUTION_NOTE,
    InvoiceBookFiles,
)
from tests.book_support import sheet_rows, sheet_xml

pytestmark = pytest.mark.req("RF-FA-09")

TITLES = [
    "Número",
    "Fecha de expedición",
    "Fecha de operación",
    "Clase",
    "NIF del cliente",
    "Cliente",
    "Descripción",
    "Base",
    "Tipo de IVA",
    "Cuota",
    "Inversión del sujeto pasivo",
    "Retención (%)",
    "Retención",
    "Total",
    "Rectifica a",
    "Por sustitución o diferencias",
    "Base rectificada",
    "Cuota rectificada",
]


def entry(sequence: int = 1, **changes: Any) -> InvoiceBookEntry:
    values: dict[str, Any] = {
        "number": DocumentNumber(Series.invoices(), 2026, sequence),
        "issue_date": date(2026, 11, 18),
        "operation_date": None,
        "invoice_type": InvoiceType.F1,
        "customer_tax_id": "B12345674",
        "customer_name": "Cliente Ejemplo",
        "description": "Reforma de baño",
        "base": Money.of("1000.00"),
        "tax_rate": TaxRate.general(),
        "tax": Money.of("210.00"),
        "withholding_rate": None,
        "withholding": Money.of("0.00"),
        "total": Money.of("1210.00"),
    }
    return InvoiceBookEntry(**{**values, **changes})


SUBSTITUTE = entry(
    number=DocumentNumber(Series.correctives(), 2026, 1),
    invoice_type=InvoiceType.R1,
    base=Money.of("800.10"),
    tax=Money.of("168.02"),
    total=Money.of("968.12"),
    rectifies=(DocumentNumber(Series.invoices(), 2026, 1),),
    correction_type=CorrectionType.SUBSTITUTION,
    rectified=(Money.of("1000.00"), Money.of("210.00")),
    rectified_withholding=Money.of("0.00"),
)


def book(*entries: InvoiceBookEntry, is_demo: bool = False) -> InvoiceBook:
    return InvoiceBook(
        period=DateRange(date(2026, 10, 1), date(2026, 12, 31)),
        entries=entries,
        totals=InvoiceBookTotals(
            base=sum_money(item.net.base for item in entries),
            tax=sum_money(item.net.tax for item in entries),
            withholding=sum_money(item.net_withholding for item in entries),
        ),
        is_demo=is_demo,
        created_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
    )


def write(found: InvoiceBook, wanted: InvoiceBookFormat) -> bytes:
    return asyncio.run(InvoiceBookFiles().write(found, wanted))


def xlsx(found: InvoiceBook) -> bytes:
    return write(found, InvoiceBookFormat.XLSX)


def csv_rows(found: InvoiceBook) -> list[list[str]]:
    text = write(found, InvoiceBookFormat.CSV).decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=";"))


def test_el_csv_lo_abre_bien_un_excel_en_espanol():
    assert write(book(entry()), InvoiceBookFormat.CSV).startswith(b"\xef\xbb\xbf")
    titles, row = csv_rows(book(entry(operation_date=date(2026, 11, 2))))
    assert titles == TITLES
    assert {title: value for title, value in zip(titles, row, strict=True) if value} == {
        "Número": "F-2026-0001",
        "Fecha de expedición": "18/11/2026",
        "Fecha de operación": "02/11/2026",
        "Clase": "F1",
        "NIF del cliente": "B12345674",
        "Cliente": "Cliente Ejemplo",
        "Descripción": "Reforma de baño",
        "Base": "1000,00",
        "Tipo de IVA": "21",
        "Cuota": "210,00",
        "Inversión del sujeto pasivo": "No",
        "Total": "1210,00",
    }


def test_la_inversion_la_retencion_y_la_rectificativa_en_sus_columnas():
    reverse = entry(tax_rate=None, tax=Money.of("0.00"), total=Money.of("1000.00"))
    withheld = entry(2, withholding_rate=Percentage(Decimal(15)), withholding=Money.of("150.00"))
    titles, *rows = csv_rows(book(reverse, withheld, SUBSTITUTE))
    first, second, third = (dict(zip(titles, row, strict=True)) for row in rows)
    assert (first["Tipo de IVA"], first["Cuota"]) == ("", "0,00")
    assert first["Inversión del sujeto pasivo"] == "Sí"
    assert (second["Retención (%)"], second["Retención"]) == ("15", "150,00")
    assert third["Rectifica a"] == "F-2026-0001"
    assert third["Por sustitución o diferencias"] == "Sustitución"
    assert (third["Base rectificada"], third["Cuota rectificada"]) == ("1000,00", "210,00")


@pytest.mark.owasp("A05")
@pytest.mark.parametrize(
    "text", ['=HYPERLINK("http://x.example";"Ver")', "+1", "-1", "@SUM(A1)", "\tx", "\r=1+1"]
)
def test_un_texto_que_parece_una_formula_no_se_ejecuta(text):
    found = book(entry(customer_name=text, description=text))
    _, row = csv_rows(found)
    assert row[5] == row[6] == f"'{text}"

    content = xlsx(found)
    assert "<f>" not in sheet_xml(content)
    assert "<hyperlink" not in sheet_xml(content)
    # Un texto (la primera comilla es de ``sheet_rows``) con el apóstrofo delante.
    assert sheet_rows(content)[1]["F"].startswith("''")


@pytest.mark.req("RN-01")
def test_un_importe_negativo_es_un_numero_con_sus_dos_cifras():
    lowered = entry(base=Money.of("-250.10"), tax=Money.of("-52.52"), total=Money.of("-302.62"))
    _, row = csv_rows(book(lowered))
    assert (row[7], row[9], row[13]) == ("-250,10", "-52,52", "-302,62")
    cells = sheet_rows(xlsx(book(lowered)))[1]
    assert [Decimal(cells[column]) for column in "HJN"] == [
        Decimal("-250.10"),
        Decimal("-52.52"),
        Decimal("-302.62"),
    ]


@pytest.mark.req("RN-01")
@pytest.mark.parametrize("amount", ["0.01", "0.10", "1234567.89", "12345678.91"])
def test_el_excel_escribe_las_cifras_del_decimal(amount):
    cells = sheet_rows(xlsx(book(entry(base=Money.of(amount)))))[1]
    assert Decimal(cells["H"]) == Decimal(amount)


def test_los_totales_del_excel_restan_lo_sustituido_y_no_son_formulas():
    content = xlsx(book(entry(), SUBSTITUTE))
    titles, first, second, totals, note = sheet_rows(content)
    assert [title[1:] for title in titles.values()] == TITLES
    assert [Decimal(row["H"]) for row in (first, second)] == [Decimal(1000), Decimal("800.10")]
    assert totals["A"] == "'Total"
    assert {column: Decimal(totals[column]) for column in "HJMN"} == {
        "H": Decimal("800.10"),
        "J": Decimal("168.02"),
        "M": Decimal(0),
        "N": Decimal("968.12"),
    }
    assert note["A"] == f"'{SUBSTITUTION_NOTE}"
    assert "<f>" not in sheet_xml(content)


def test_el_csv_no_lleva_totales_y_un_libro_vacio_solo_los_titulos():
    assert len(csv_rows(book(entry(), entry(2)))) == 3
    assert csv_rows(book()) == [TITLES]
    _, totals = sheet_rows(xlsx(book()))
    assert Decimal(totals["N"]) == 0


@pytest.mark.req("RN-13")
def test_en_la_demostracion_la_primera_fila_lo_dice():
    assert sheet_rows(xlsx(book(entry(), is_demo=True)))[0] == {"A": f"'{DEMO_ROW}"}
    assert sheet_rows(xlsx(book(entry())))[0]["A"] == "'Número"


def test_la_hora_del_fichero_es_la_del_libro_y_no_la_del_sistema():
    with zipfile.ZipFile(io.BytesIO(xlsx(book(entry())))) as files:
        core = files.read("docProps/core.xml").decode()
    assert "2026-12-17T09:00:00Z" in core
