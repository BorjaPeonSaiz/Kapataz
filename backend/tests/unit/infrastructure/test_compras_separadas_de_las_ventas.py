"""Las tablas de compras solo las tocan los módulos de compras (RN-14, RN-15, ADR-036).

Prueba estructural. El contrato de import-linter impide que un módulo de ventas
importe ``domain.purchases``, pero no ve las filas de ``tables.py`` ni el SQL de
texto: una consulta de ventas podría leer ``purchase_lines`` sin romperlo (S9b-42).

Si falla con un cambio legítimo, se discute antes de tocar las listas.
"""

import re
from pathlib import Path

import pytest

import kapataz

pytestmark = [pytest.mark.req("RN-14"), pytest.mark.req("RN-15")]

SRC = Path(kapataz.__file__).resolve().parent
PERSISTENCE = "infrastructure/persistence"
ROWS = re.compile(r"\b(?:Purchase(?:Document|Line)Row|PurchaseVatRowRow|SupplierRow)\b")
SQL = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|ONLY)\s+(?:\"?public\"?\.)?\"?(?:purchase_\w+|suppliers)\b",
    re.IGNORECASE,
)
ROW_USERS = {
    f"{PERSISTENCE}/tables.py",
    f"{PERSISTENCE}/purchase_repository.py",
    f"{PERSISTENCE}/purchase_queries.py",
}
# Solo mira si el documento de una compra es sospechoso (ADR-019): no devuelve ningún importe.
SQL_USERS = {f"{PERSISTENCE}/suspicious_sources.py"}


def _modules_with(pattern: re.Pattern[str]) -> set[str]:
    return {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    }


def test_las_filas_de_compras_solo_las_usan_sus_modulos():
    assert _modules_with(ROWS) == ROW_USERS


def test_ningun_otro_sql_de_texto_lee_ni_escribe_las_compras():
    assert _modules_with(SQL) == SQL_USERS


@pytest.mark.parametrize(
    "source",
    ["select(PurchaseLineRow.unit_price)", "tables.SupplierRow", "PurchaseVatRowRow as V"],
)
def test_el_detector_ve_las_filas(source):
    assert ROWS.search(source)


@pytest.mark.parametrize(
    "source",
    [
        "SELECT 1 FROM purchase_lines",
        "join suppliers s ON true",
        'UPDATE public."purchase_documents" SET',
    ],
)
def test_el_detector_ve_el_sql(source):
    assert SQL.search(source)
