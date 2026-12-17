"""Leer en las pruebas el Excel del libro de facturas, sin una biblioteca para ello."""

import io
import re
import zipfile
from xml.etree import ElementTree as ET

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def sheet_xml(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        return book.read("xl/worksheets/sheet1.xml").decode()


def sheet_rows(content: bytes) -> list[dict[str, str]]:
    """Cada fila, por letra de columna: los textos como ``'texto`` y los números tal cual."""
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        # El XML lo acaba de escribir la app: no es de fuera.
        strings = ET.fromstring(book.read("xl/sharedStrings.xml"))  # noqa: S314
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))  # noqa: S314
    shared = ["".join(node.itertext()) for node in strings.findall("m:si", _NS)]
    rows = []
    for row in sheet.iterfind(".//m:row", _NS):
        cells: dict[str, str] = {}
        for cell in row.findall("m:c", _NS):
            value = cell.findtext("m:v", namespaces=_NS)
            if value is None:
                continue
            column = re.sub(r"\d", "", cell.attrib["r"])
            cells[column] = f"'{shared[int(value)]}" if cell.get("t") == "s" else value
        rows.append(cells)
    return rows
