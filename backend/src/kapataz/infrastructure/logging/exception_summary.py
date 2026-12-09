"""Un fallo inesperado en el log, sin el mensaje de ninguna excepción (S6-05, ADR-015).

``safe_traceback`` quita el texto de los errores de la base de datos, pero el
de las demás excepciones lo escribe entero y después solo se enmascaran los
patrones conocidos (NIF, email, teléfono, IBAN). Donde la excepción puede ser
cualquiera y llevar datos de la cuenta en el mensaje (el chat, el progreso de
la ingesta y el error 500 de la API), eso no basta: un ``ValidationError`` de
Pydantic cita ``input_value``, y un nombre o una dirección no tienen patrón.

``exception_summary`` da el tipo y la traza como la de Python (marcos,
encadenamiento y grupos), pero de cada excepción solo su tipo, sin mensaje
ni notas, sea cual sea. De un error de la base de datos añade lo que lo
identifica sin datos, como ``safe_traceback``: el SQLSTATE y los nombres de
la restricción, la tabla, la columna y el esquema.

No importa SQLAlchemy ni el driver (los reconoce por sus atributos): la API lo
usa y no conoce la persistencia (contrato de import-linter, R4-08).
"""

import traceback
from collections.abc import Iterator
from typing import Final

_CAUSE: Final = "\nThe above exception was the direct cause of the following exception:\n\n"
_CONTEXT: Final = "\nDuring handling of the above exception, another exception occurred:\n\n"
# Atributos de diagnóstico de asyncpg (en la excepción) y de psycopg (en ``diag``)
# que solo nombran objetos del esquema; los mismos que ``safe_traceback``.
_DIAGNOSTICS: Final = (
    ("constraint_name", "restriccion"),
    ("table_name", "tabla"),
    ("column_name", "columna"),
    ("schema_name", "esquema"),
)


def exception_summary(error: BaseException) -> dict[str, str]:
    """Campos del log de un fallo inesperado: ``tipo`` y ``traza``, sin mensajes."""
    return {"tipo": _qualified_name(error), "traza": traceback_without_messages(error)}


def traceback_without_messages(error: BaseException) -> str:
    """La traza de ``error`` con solo el tipo de cada excepción (y los datos técnicos de la BD)."""
    return "".join(_chain(error, seen=set())).removesuffix("\n")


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
    yield " ".join((_qualified_name(error), *_database_details(error))) + "\n"
    if isinstance(error, BaseExceptionGroup):
        for index, inner in enumerate(error.exceptions, start=1):
            yield f"\n+---------------- {index} ----------------\n"
            yield from _chain(inner, seen=seen)


def _database_details(error: BaseException) -> Iterator[str]:
    """SQLSTATE y objetos del esquema, si los tiene el error o el del driver que envuelve."""
    for source in (error, getattr(error, "orig", None)):
        sqlstate = _attribute(source, "sqlstate") or _attribute(source, "pgcode")
        if sqlstate is None:
            continue
        yield f"sqlstate={sqlstate}"
        diag = getattr(source, "diag", None)
        for attribute, label in _DIAGNOSTICS:
            value = _attribute(source, attribute) or _attribute(diag, attribute)
            if value:
                yield f"{label}={value}"
        return


def _qualified_name(error: BaseException) -> str:
    kind = type(error)
    return f"{kind.__module__}.{kind.__qualname__}"


def _attribute(source: object, name: str) -> str | None:
    value = getattr(source, name, None) if source is not None else None
    return value if isinstance(value, str) and value else None
