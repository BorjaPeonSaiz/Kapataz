"""Qué regla de la base de datos ha saltado: el SQLSTATE de un error, sin su texto.

Los triggers de las migraciones lanzan códigos propios de la clase ``KZ``
(arquitectura §5.4). La API los traduce a problemas RFC 9457; el texto de
PostgreSQL no se lee nunca, porque puede citar la fila rechazada (S2-03).
"""

from sqlalchemy.exc import DBAPIError


def sqlstate_of(error: BaseException) -> str | None:
    """El SQLSTATE de un error de SQLAlchemy sobre asyncpg o psycopg; None si no hay."""
    source = error.orig if isinstance(error, DBAPIError) else error
    for attribute in ("sqlstate", "pgcode"):
        value = getattr(source, attribute, None)
        if isinstance(value, str) and value:
            return value
    return None
