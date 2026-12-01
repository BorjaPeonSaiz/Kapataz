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

Si una prueba falla con un cambio legítimo, el cambio se discute (y ADR-017 se
modifica) antes de tocar estas listas.
"""

import ast
import inspect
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


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.alias):
        # El nombre importado, no el alias: «import HistoricalLineRow as H» cuenta.
        return node.name
    return ""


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
        not in {REPOSITORY_MODULE, "infrastructure/persistence/tables.py"}
        if (names := row_names(_parse(path)))
    }
    assert offenders == {}, offenders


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
