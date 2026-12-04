"""El histórico importado no se modifica después de crearse (RF-IN-09, ADR-017).

Prueba estructural: lee el código con ``ast`` y los tipos con ``inspect``, sin
base de datos. La base de datos tiene su propia barrera (triggers ``KZF08``,
``tests/integration/documents/test_historico_trigger_solo_lectura.py``); esta
comprueba que ningún camino de la app llega a necesitarla.

Lo que el histórico permite, y por qué:

- ``add``: crearlo. Solo al aprobar un documento (``ApproveDocument``) y al
  cargar el espacio de demostración, que aprueba sus documentos por el mismo
  camino del dominio (``SourceDocument.approve``).
- ``get_for_document``: leerlo, desde cualquier sitio.
- ``delete_for_document``: retirarlo al excluir su documento (RN-08), en la
  misma transacción. Corregir un histórico es excluir, reabrir y aprobar otra
  vez: se borra y se crea otro, nunca se modifica.
- ``reassign_customer``: **se queda.** Es la única modificación que admite
  ADR-017 (cierre, decisión 2) y la que deja pasar el trigger de la base de
  datos: al confirmar la fusión de dos clientes (RF-IN-08), el histórico pasa
  al cliente que se conserva. No toca nada de lo impreso: recibe dos
  ``CustomerId`` y no un histórico, así que no puede llevar otros cambios.
  Hoy no lo llama ningún caso de uso, porque la fusión de clientes ya
  existentes aún no tiene pantalla; quitarlo obligaría a reabrir el puerto y
  el trigger cuando llegue. Mientras tanto la lista de quién puede llamarlo
  está vacía y añadir un caso de uso es una decisión explícita.

Además de los métodos del puerto y de las tablas de SQLAlchemy, la guarda
recorre los literales de texto de ``src/`` (SQL con ``text(...)``): fuera del
repositorio, ninguno escribe en una tabla ``historical_*`` (``INSERT``,
``UPDATE``, ``DELETE``, ``TRUNCATE`` o ``MERGE``). Leer con SQL de texto sí
se puede, como hace el índice de búsqueda (``search_index_repository.py``,
``FOR SHARE`` y la lista de documentos indexables; Bloque 5, fase 2.3).

Las consultas del agente (``BillingQueries``, ADR-017: el total suma emitidas e
histórico) leen las tablas del histórico con SQLAlchemy Core desde su propio
adaptador. Ese módulo solo puede leer: la guarda comprueba que no construye ni
ejecuta ninguna escritura (Bloque 6, fase 2.1).

Si una prueba falla con un cambio legítimo, el cambio se discute (y ADR-017 se
modifica) antes de tocar estas listas.
"""

import ast
import inspect
import re
from collections.abc import Iterator
from pathlib import Path
from typing import get_type_hints

import pytest

import kapataz
from kapataz.application.ports.documents import HistoricalRepository
from kapataz.domain.customers.model import CustomerId
from kapataz.infrastructure.persistence.document_repository import SqlHistoricalRepository
from tests.fakes.memory_uow import MemoryHistorical

pytestmark = [pytest.mark.req("RF-IN-09"), pytest.mark.req("RN-F-08")]

SRC = Path(kapataz.__file__).resolve().parent
# Donde viven los casos de uso y los endpoints.
CALLERS = (SRC / "application", SRC / "api")
REPOSITORY_MODULE = "infrastructure/persistence/document_repository.py"

READ = "get_for_document"
CREATE = "add"
REMOVE = "delete_for_document"
REASSIGN = "reassign_customer"
PORT_METHODS = frozenset({READ, CREATE, REMOVE, REASSIGN})

# Quién puede llamar a cada método que cambia el histórico. Leer, cualquiera.
ALLOWED_CALLERS: dict[str, frozenset[str]] = {
    CREATE: frozenset(
        {
            "application/use_cases/documents/approve_document.py",
            "application/use_cases/demo_space_loader.py",
        }
    ),
    REMOVE: frozenset({"application/use_cases/documents/exclude_document.py"}),
    # Vacía hasta que exista la fusión de clientes ya existentes (RF-IN-08).
    REASSIGN: frozenset(),
}
HISTORICAL_ROWS = frozenset(
    {"HistoricalInvoiceRow", "HistoricalQuoteRow", "HistoricalLineRow", "HistoricalVatRowRow"}
)
# Una sentencia SQL que escribe en una tabla del histórico, con o sin esquema y
# comillas. TRUNCATE admite varias tablas: basta con que una sea del histórico.
_TABLE = r"""(?:"?public"?\s*\.\s*)?"?historical_\w+"""
HISTORICAL_SQL_WRITE = re.compile(
    rf"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO)\s+(?:ONLY\s+)?{_TABLE}"
    rf"|\bTRUNCATE\b[^;]*?{_TABLE}",
    re.IGNORECASE,
)
# Lo que lee las tablas del histórico con SQLAlchemy, sin escribir nada.
ORM_READERS = frozenset({"infrastructure/persistence/billing_queries.py"})
# Llamadas que escriben con SQLAlchemy (Core o sesión). Un lector no hace ninguna.
WRITE_CALLS = frozenset(
    {
        "insert",
        "update",
        "delete",
        "merge",
        "add",
        "add_all",
        "flush",
        "with_for_update",
        "bulk_save_objects",
        "bulk_insert_mappings",
        "bulk_update_mappings",
    }
)
# Lo que sí lee el histórico con SQL de texto (para comprobar que la guarda lo ve).
SQL_READERS = frozenset({"infrastructure/persistence/search_index_repository.py"})


def _python_files(root: Path) -> Iterator[Path]:
    yield from sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _public_methods(cls: type) -> set[str]:
    return {
        name
        for name, member in vars(cls).items()
        if not name.startswith("_") and inspect.isfunction(member)
    }


def historical_uses(tree: ast.AST) -> list[tuple[int, str]]:
    """Cada uso del repositorio del histórico (``<uow>.historical``) con el método que llama.

    Un ``.historical`` que no va seguido de un método (``repo = uow.historical``)
    sale como ``"?"``: esconde las llamadas de las demás reglas.
    """
    called: set[int] = set()
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "historical"
        ):
            called.add(id(node.value))
            found.append((node.lineno, node.attr))
    found.extend(
        (node.lineno, "?")
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "historical" and id(node) not in called
    )
    return sorted(found)


def row_names(tree: ast.AST) -> list[tuple[int, str]]:
    """Nombres de las tablas del histórico: fuera del repositorio, nadie las toca."""
    return sorted(
        (getattr(node, "lineno", 0), name)
        for node in ast.walk(tree)
        for name in (_name(node),)
        if name in HISTORICAL_ROWS
    )


def write_calls(tree: ast.AST) -> list[tuple[int, str]]:
    """Cada llamada que escribe con SQLAlchemy: un lector del histórico no tiene ninguna."""
    return sorted(
        (node.lineno, name)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for name in (_name(node.func),)
        if name in WRITE_CALLS
    )


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.alias):
        # El nombre importado, no el alias: «import HistoricalLineRow as H» cuenta.
        return node.name
    return ""


def string_literals(tree: ast.AST) -> list[tuple[int, str]]:
    """Los textos literales del módulo, con la línea en que empiezan.

    Las cadenas adyacentes ya llegan unidas en el árbol. De un f-string y de
    una suma de cadenas sale también el texto entero, con cada parte variable
    como un espacio: así se ve «UPDATE historical_invoices» aunque esté
    partido entre trozos.
    """
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append((node.lineno, node.value))
        elif isinstance(node, ast.JoinedStr | ast.BinOp):
            joined = _joined_text(node)
            if joined is not None:
                found.append((node.lineno, joined))
    return sorted(found)


def _joined_text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(_joined_text(part) or " " for part in node.values)
    if isinstance(node, ast.FormattedValue):
        return " "
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _joined_text(node.left), _joined_text(node.right)
        if left is None and right is None:
            return None
        return (left or " ") + (right or " ")
    return None


def historical_sql_writes(tree: ast.AST) -> list[tuple[int, str]]:
    """Cada escritura SQL sobre una tabla del histórico que aparece en un literal."""
    return [
        (line, match.group())
        for line, literal in string_literals(tree)
        for match in HISTORICAL_SQL_WRITE.finditer(literal)
    ]


def _callers() -> Iterator[tuple[str, ast.Module]]:
    for root in CALLERS:
        for path in _python_files(root):
            yield path.relative_to(SRC).as_posix(), _parse(path)


# ----------------------------------------------------------------- el puerto


def test_el_puerto_del_historico_no_tiene_metodos_que_lo_modifiquen():
    assert _public_methods(HistoricalRepository) == PORT_METHODS, (
        "Un método nuevo en HistoricalRepository es una decisión de ADR-017: "
        "el histórico solo se crea, se lee, se retira al excluir y cambia de cliente."
    )


@pytest.mark.req("RF-IN-08")
def test_reasignar_el_cliente_no_puede_llevar_otros_cambios():
    hints = get_type_hints(HistoricalRepository.reassign_customer)
    parameters = list(inspect.signature(HistoricalRepository.reassign_customer).parameters)
    assert parameters == ["self", "from_customer", "to_customer"]
    assert hints == {"from_customer": CustomerId, "to_customer": CustomerId, "return": int}


@pytest.mark.parametrize("implementation", [SqlHistoricalRepository, MemoryHistorical])
def test_las_implementaciones_no_anaden_metodos_al_puerto(implementation: type):
    # Un método público de más en el adaptador sería una puerta que el puerto no enseña.
    assert _public_methods(implementation) == PORT_METHODS


@pytest.mark.req("RF-IN-08")
def test_el_adaptador_solo_actualiza_el_cliente_y_solo_al_reasignarlo():
    tree = _parse(SRC / REPOSITORY_MODULE)
    [repository] = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == SqlHistoricalRepository.__name__
    ]
    updates: list[tuple[str, list[str]]] = []
    for method in repository.body:
        if not isinstance(method, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        for node in ast.walk(method):
            if isinstance(node, ast.Call) and _name(node.func) == "update":
                updates.append((method.name, []))
            elif isinstance(node, ast.Call) and _name(node.func) == "values":
                updates.append((method.name, [k.arg or "**" for k in node.keywords]))
    assert sorted(updates) == [(REASSIGN, []), (REASSIGN, ["customer_id"])]


# ----------------------------------------------------------------- casos de uso y endpoints


def test_ningun_caso_de_uso_ni_endpoint_modifica_el_historico():
    offenders = {
        rel: bad
        for rel, tree in _callers()
        if (
            bad := [
                f"{line}: historical.{method}"
                for line, method in historical_uses(tree)
                if method != READ and rel not in ALLOWED_CALLERS.get(method, frozenset())
            ]
        )
    }
    assert offenders == {}, (
        "El histórico solo se crea al aprobar, se retira al excluir y cambia de cliente "
        f"al fusionar clientes (ADR-017, RF-IN-09): {offenders}"
    )


def test_fuera_del_repositorio_nadie_usa_las_tablas_del_historico():
    offenders = {
        rel: names
        for path in _python_files(SRC)
        if (rel := path.relative_to(SRC).as_posix())
        not in {REPOSITORY_MODULE, "infrastructure/persistence/tables.py", *ORM_READERS}
        if (names := row_names(_parse(path)))
    }
    assert offenders == {}, offenders


def test_quien_lee_las_tablas_del_historico_no_escribe_nada():
    for rel in ORM_READERS:
        tree = _parse(SRC / rel)
        # Sigue leyéndolas (si no, la excepción sobra) y no escribe en ninguna tabla.
        assert row_names(tree), rel
        assert write_calls(tree) == [], rel
        assert historical_sql_writes(tree) == [], rel


def test_fuera_del_repositorio_ningun_sql_de_texto_escribe_en_el_historico():
    offenders = {
        rel: writes
        for path in _python_files(SRC)
        if (rel := path.relative_to(SRC).as_posix()) != REPOSITORY_MODULE
        if (writes := historical_sql_writes(_parse(path)))
    }
    assert offenders == {}, (
        "Solo el repositorio del histórico lo crea, lo retira y le cambia el cliente; "
        f"los demás solo lo leen (ADR-017, RF-IN-09): {offenders}"
    )


def test_la_guarda_de_sql_ve_quien_lee_el_historico_con_sql_de_texto():
    # Si el índice de búsqueda dejara de leer el histórico con SQL de texto (o se
    # moviera), la prueba anterior pasaría sin mirar ese camino.
    for rel in SQL_READERS:
        literals = [text for _, text in string_literals(_parse(SRC / rel))]
        assert any(re.search(r"\bFROM\s+historical_\w+", text) for text in literals), rel
        assert historical_sql_writes(_parse(SRC / rel)) == [], rel


def test_la_lista_de_permitidos_sigue_viva():
    # Si approve_document o exclude_document cambian de forma, la prueba de los
    # casos de uso pasaría sin comprobar nada: cada permitido tiene que usar su método.
    for method, allowed in ALLOWED_CALLERS.items():
        for rel in allowed:
            assert method in {m for _, m in historical_uses(_parse(SRC / rel))}, (rel, method)


@pytest.mark.parametrize(
    ("source", "method"),
    [
        ("await uow.historical.add(h)", CREATE),
        ("await self._uow.historical.reassign_customer(a, b)", REASSIGN),
        ("repo = uow.historical\nawait repo.delete_for_document(d)", "?"),
        ("await uow.historical.update(h)", "update"),
    ],
)
def test_el_detector_ve_cada_uso(source: str, method: str):
    assert method in {m for _, m in historical_uses(ast.parse(source))}


def test_el_detector_ve_las_tablas():
    source = "from x import HistoricalInvoiceRow as H\nupdate(tables.HistoricalLineRow)"
    found = {name for _, name in row_names(ast.parse(source))}
    assert found == {"HistoricalInvoiceRow", "HistoricalLineRow"}


@pytest.mark.parametrize(
    "source",
    [
        "update(HistoricalInvoiceRow).values(subject='x')",
        "insert(tables.HistoricalLineRow)",
        "session.add(row)",
        "select(HistoricalQuoteRow).with_for_update()",
    ],
)
def test_el_detector_ve_cada_escritura_con_sqlalchemy(source: str):
    assert write_calls(ast.parse(source)), source


def test_el_detector_deja_pasar_una_lectura_con_sqlalchemy():
    source = "await session.execute(select(HistoricalInvoiceRow.id).where(x).limit(5))"
    assert write_calls(ast.parse(source)) == []


@pytest.mark.parametrize(
    "source",
    [
        'text("INSERT INTO historical_lines (id) VALUES (:id)")',
        'text("UPDATE historical_invoices SET subject = :s")',
        'text("update public.historical_quotes set total = 0")',
        "text('DELETE FROM \"historical_vat_rows\" WHERE id = :id')",
        'text("TRUNCATE chunks, historical_invoices")',
        'text("MERGE INTO historical_quotes q USING x ON true WHEN MATCHED THEN DELETE")',
        'text("WITH gone AS (DELETE FROM ONLY historical_invoices RETURNING id) SELECT 1")',
        'text("UPDATE " "historical_invoices SET subject = :s")',
        'text(f"UPDATE historical_invoices SET {column} = :v")',
        'text("DELETE FROM " + "historical_lines")',
    ],
)
def test_el_detector_ve_cada_escritura_sql(source: str):
    assert historical_sql_writes(ast.parse(source)), source


@pytest.mark.parametrize(
    "source",
    [
        'text("SELECT id FROM historical_invoices WHERE tenant_id = :t FOR SHARE")',
        'text("SELECT id FROM historical_quotes FOR UPDATE")',
        'text("DELETE FROM chunks WHERE historical_invoice_id = :h")',
        'text("UPDATE chunks SET customer_id = :c")',
        '"""La exclusión hace un DELETE y el histórico cae en cascada."""',
    ],
)
def test_el_detector_no_confunde_una_lectura_con_una_escritura(source: str):
    assert historical_sql_writes(ast.parse(source)) == [], source
