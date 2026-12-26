"""Lo común a las consultas que lanzan las herramientas del agente: acotadas en tiempo (S6-14).

Cada consulta fija en su transacción ``statement_timeout``
(``STATEMENT_TIMEOUT``, con ``set_config(..., true)``, que es ``SET LOCAL``) y,
al terminar, repone el que había: la propuesta de precios consulta en la misma
transacción en la que se guarda el borrador, y el límite no alcanza a ninguna
escritura. Si el tiempo se agota, ``BillingQueryTimeoutError``, sin el texto
de PostgreSQL.
"""

from collections.abc import Callable, Coroutine, Mapping
from functools import wraps
from typing import Any, Concatenate, Final

import structlog
from sqlalchemy import ColumnElement, func, literal_column, text
from sqlalchemy.engine import Result
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Executable

from kapataz.application.ports.billing_queries import BillingQueryTimeoutError
from kapataz.infrastructure.persistence.session_config import set_statement_timeout
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

_log = structlog.get_logger(__name__)

# La misma configuración que la búsqueda (migración 0015) y que los índices de
# concepto (0018 y 0028): si cambia aquí y no allí, PostgreSQL deja de usarlos.
TEXT_SEARCH_CONFIG: Final = "public.kapataz_es"
REGCONFIG: Final[ColumnElement[Any]] = literal_column(f"'{TEXT_SEARCH_CONFIG}'::regconfig")
# Similitud de trigramas mínima para proponer un cliente o un proveedor por su nombre.
NAME_SIMILARITY: Final = 0.3
# Con los índices, estas consultas tardan milisegundos; el mismo que la búsqueda.
STATEMENT_TIMEOUT: Final = "2s"
# SQLSTATE de una sentencia cancelada por ``statement_timeout``.
QUERY_CANCELED: Final = "57014"

_TIMEOUT = text("SELECT current_setting('statement_timeout')")
_SIMILARITY = text("SELECT set_config('pg_trgm.similarity_threshold', :threshold, true)")


class BoundedQueries:
    """Base de un adaptador de consultas: su sesión, su cuenta y su tiempo máximo."""

    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def _run(
        self, statement: Executable, parameters: Mapping[str, object] | None = None
    ) -> Result[Any]:
        """Ejecuta ``statement``; si pasa de su tiempo, ``BillingQueryTimeoutError``."""
        try:
            return await self._session.execute(statement, parameters)
        except DBAPIError as error:
            if sqlstate_of(error) != QUERY_CANCELED:
                raise
            # Sin la consulta ni el texto de PostgreSQL: solo que no terminó.
            _log.warning("consulta_del_agente_sin_tiempo", limite=STATEMENT_TIMEOUT)
            msg = "La consulta no ha terminado a tiempo."
            raise BillingQueryTimeoutError(msg) from None

    async def _set_name_similarity(self) -> None:
        """Umbral de la transacción para el operador %, que usa los índices de trigramas."""
        await self._session.execute(_SIMILARITY, {"threshold": str(NAME_SIMILARITY)})


def bounded[Q: BoundedQueries, **P, T](
    query: Callable[Concatenate[Q, P], Coroutine[Any, Any, T]],
) -> Callable[Concatenate[Q, P], Coroutine[Any, Any, T]]:
    """Fija el tiempo máximo de las sentencias de ``query`` y, al terminar, repone el de antes.

    Si ``query`` falla no se repone: tras un error de PostgreSQL la transacción
    ya no admite más sentencias, y al deshacerla se pierde el ``SET LOCAL``.
    """

    @wraps(query)
    async def wrapper(self: Q, /, *args: P.args, **kwargs: P.kwargs) -> T:
        session = self._session
        previous = (await session.execute(_TIMEOUT)).scalar_one()
        await set_statement_timeout(session, STATEMENT_TIMEOUT)
        result = await query(self, *args, **kwargs)
        await set_statement_timeout(session, previous)
        return result

    return wrapper


def description_vector(column: Any) -> ColumnElement[Any]:  # noqa: ANN401 - columna de SQLAlchemy
    """La expresión de los índices de concepto de la 0018 y la 0028, tal cual."""
    return func.to_tsvector(REGCONFIG, column)
