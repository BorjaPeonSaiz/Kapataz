"""Trazas de error sin el texto de los errores de la base de datos (S2-03, ADR-015).

PostgreSQL detalla en ``DETAIL`` la fila rechazada («Failing row contains
(…)») o la clave repetida («Key (tenant_id, tax_id)=(…, 12345678Z)»), con
nombres, NIF y domicilios. ``hide_parameters`` de SQLAlchemy quita los
parámetros de la consulta, pero no ese texto: viaja en el mensaje de la
excepción de asyncpg (o de psycopg, en la cola) que SQLAlchemy encadena, y la
traza estándar lo escribiría entero. El mensaje principal tampoco es seguro:
«invalid input syntax for type …: "…"» cita el valor.

Aquí se forma la traza como la de Python (marcos, encadenamiento y grupos),
pero de cada error de la base de datos solo se escribe su tipo y lo que
identifica el fallo sin datos: el SQLSTATE y los nombres de la restricción,
la tabla, la columna y el esquema. El resto de excepciones se escribe como
siempre; después, ``mask_personal_data`` enmascara los patrones conocidos.
"""

import traceback
from collections.abc import Iterator
from types import TracebackType
from typing import Final

from sqlalchemy.exc import StatementError

OMITTED: Final = "mensaje de la base de datos omitido (puede llevar datos personales)"

# Paquetes cuyos errores llevan texto de PostgreSQL.
_DATABASE_PACKAGES: Final = frozenset({"asyncpg", "psycopg", "psycopg2"})
# Atributos de diagnóstico de asyncpg (en la excepción) y de psycopg (en ``diag``)
# que solo nombran objetos del esquema.
_DIAGNOSTICS: Final = (
    ("constraint_name", "restriccion"),
    ("table_name", "tabla"),
    ("column_name", "columna"),
    ("schema_name", "esquema"),
)
_CAUSE: Final = "\nThe above exception was the direct cause of the following exception:\n\n"
_CONTEXT: Final = "\nDuring handling of the above exception, another exception occurred:\n\n"

type ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]


def is_database_error(error: BaseException) -> bool:
    """Un error con texto de PostgreSQL: de SQLAlchemy al ejecutar, de asyncpg o de psycopg."""
    if isinstance(error, StatementError):
        return True
    module = type(error).__module__
    return (
        module.split(".", 1)[0] in _DATABASE_PACKAGES
        # Los errores DB-API con los que SQLAlchemy envuelve los del driver.
        or module.startswith("sqlalchemy.dialects.")
        or hasattr(error, "sqlstate")
    )


def describe_database_error(error: BaseException) -> str:
    """Tipo, SQLSTATE y objetos del esquema implicados; nunca el mensaje ni ``DETAIL``."""
    source = getattr(error, "orig", None) if isinstance(error, StatementError) else error
    parts = [f"{_qualified_name(error)}: {OMITTED}"]
    sqlstate = _attribute(source, "sqlstate") or _attribute(source, "pgcode")
    if sqlstate:
        parts.append(f"sqlstate={sqlstate}")
    diag = getattr(source, "diag", None)
    for attribute, label in _DIAGNOSTICS:
        value = _attribute(source, attribute) or _attribute(diag, attribute)
        if value:
            parts.append(f"{label}={value}")
    return " ".join(parts)


def format_exception_safely(exc_info: ExcInfo) -> str:
    """La traza de ``exc_info`` con los errores de la base de datos descritos sin su texto.

    Sin el salto de línea final, como ``structlog.processors.format_exc_info``.
    """
    return "".join(_chain(exc_info[1], seen=set())).removesuffix("\n")


def _chain(error: BaseException, *, seen: set[int]) -> Iterator[str]:
    seen.add(id(error))
    cause, context = error.__cause__, error.__context__
    if cause is not None and id(cause) not in seen:
        yield from _chain(cause, seen=seen)
        yield _CAUSE
    elif context is not None and not error.__suppress_context__ and id(context) not in seen:
        yield from _chain(context, seen=seen)
        yield _CONTEXT
    if error.__traceback__ is not None:
        yield "Traceback (most recent call last):\n"
        yield from traceback.format_list(traceback.extract_tb(error.__traceback__))
    yield _describe(error)
    if isinstance(error, BaseExceptionGroup):
        for index, inner in enumerate(error.exceptions, start=1):
            yield f"\n+---------------- {index} ----------------\n"
            yield from _chain(inner, seen=seen)


def _describe(error: BaseException) -> str:
    if is_database_error(error):
        return describe_database_error(error) + "\n"
    return "".join(traceback.format_exception_only(error))


def _qualified_name(error: BaseException) -> str:
    kind = type(error)
    return f"{kind.__module__}.{kind.__qualname__}"


def _attribute(source: object, name: str) -> str | None:
    value = getattr(source, name, None) if source is not None else None
    return value if isinstance(value, str) and value else None
