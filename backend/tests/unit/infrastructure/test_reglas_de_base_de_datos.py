"""La unidad de trabajo traduce las reglas de la base de datos a errores de la aplicación.

``KZF02`` (factura emitida, RN-F-02) y ``KZF08`` (histórico, RN-F-08 y RN-08)
salen del bloque de la unidad de trabajo como su ``DatabaseRuleError``, con
su slug; ni los casos de uso ni la API conocen los SQLSTATE (R4-08, S4-12).
``KZF08`` lleva dos reglas, y la etiqueta con la que empieza el mensaje del
trigger dice cuál. El log lleva el SQLSTATE, nunca el texto de PostgreSQL.

Sin base de datos: el error se lanza dentro del bloque, como lo lanzaría una
escritura o el ``commit``. Contra PostgreSQL lo comprueban
``tests/integration/documents/test_aprobado_con_historico.py`` y
``test_historico_alta_atada.py``.
"""

import asyncio
from collections.abc import Iterator

import pytest
from sqlalchemy.exc import DBAPIError, InternalError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from kapataz.application.errors import (
    ApprovalHistoricalMismatchError,
    BillingRuleError,
    DatabaseRuleError,
    HistoricalReadOnlyError,
    IssuedInvoiceImmutableError,
    PurchaseReadOnlyError,
)
from kapataz.infrastructure.persistence.sql_errors import BILLING_RULES, rule_of
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory

_ROW = "Failing row contains (Construcciones Ruiz, B12345674)"


class _DriverError(Exception):
    """El error de asyncpg: el mensaje principal en ``message``."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class _AdaptedError(Exception):
    """El que SQLAlchemy pone en ``orig``: SQLSTATE propio y el del driver encadenado."""

    def __init__(self, sqlstate: str, message: str) -> None:
        super().__init__(f"<class 'asyncpg.exceptions.RaiseError'>: {message}\n{_ROW}")
        self.sqlstate = sqlstate
        self.__cause__ = _DriverError(message)


@pytest.fixture
def engine() -> Iterator[AsyncEngine]:
    # No se conecta: la sesión no ejecuta nada.
    engine = create_async_engine("postgresql+asyncpg://nadie:nada@127.0.0.1:1/ninguna")
    yield engine
    asyncio.run(engine.dispose())


def _raised_in_block(engine: AsyncEngine, sqlstate: str, message: str) -> BaseException:
    factory = SqlAlchemyUnitOfWorkFactory(engine)

    async def scenario() -> None:
        async with factory():
            raise InternalError("UPDATE …", None, _AdaptedError(sqlstate, message))

    with pytest.raises((DatabaseRuleError, DBAPIError)) as raised:
        asyncio.run(scenario())
    return raised.value


@pytest.mark.req("RN-F-02")
@pytest.mark.req("RF-IN-09")
@pytest.mark.req("RN-08")
@pytest.mark.parametrize(
    ("sqlstate", "message", "expected", "slug"),
    [
        (
            "KZF02",
            "RN-F-02: una factura emitida no se modifica; se rectifica.",
            IssuedInvoiceImmutableError,
            "factura-emitida-inmutable",
        ),
        (
            "KZF08",
            "RN-F-08: el histórico importado no se modifica; solo cambia su cliente.",
            HistoricalReadOnlyError,
            "historico-no-modificable",
        ),
        (
            "KZF08",
            "RN-F-08: extractions no se modifica; se guarda otra versión.",
            HistoricalReadOnlyError,
            "historico-no-modificable",
        ),
        (
            "KZC01",
            "ADR-036: una compra no se modifica; solo cambia su proveedor.",
            PurchaseReadOnlyError,
            "compra-no-modificable",
        ),
        (
            "KZF08",
            "RN-08: un documento aprobado tiene su histórico.",
            ApprovalHistoricalMismatchError,
            "cambio-de-estado-de-documento-no-permitido",
        ),
        (
            "KZF08",
            "RN-08: un documento que no está aprobado no tiene histórico.",
            ApprovalHistoricalMismatchError,
            "cambio-de-estado-de-documento-no-permitido",
        ),
    ],
)
def test_la_regla_sale_como_error_de_la_aplicacion_con_su_slug(
    engine: AsyncEngine,
    sqlstate: str,
    message: str,
    expected: type[DatabaseRuleError],
    slug: str,
) -> None:
    error = _raised_in_block(engine, sqlstate, message)

    assert type(error) is expected
    assert isinstance(error, DatabaseRuleError)
    assert (error.slug, error.sqlstate) == (slug, sqlstate)
    # El texto de PostgreSQL no viaja en el error de la aplicación.
    assert "Construcciones" not in str(error)
    assert isinstance(error.__cause__, DBAPIError)


@pytest.mark.req("RN-F-01")
@pytest.mark.req("RN-F-04")
@pytest.mark.req("RN-F-07")
@pytest.mark.parametrize("sqlstate", BILLING_RULES)
def test_las_reglas_de_facturacion_salen_con_un_solo_problema_generico(
    engine: AsyncEngine, sqlstate: str
) -> None:
    # El dominio las comprueba antes: si salta una, es un error nuestro (docs/08 §2).
    error = _raised_in_block(engine, sqlstate, "RN-F-01: un contador solo avanza de uno en uno.")

    assert type(error) is BillingRuleError
    assert (error.slug, error.sqlstate) == ("regla-de-facturacion-incumplida", sqlstate)


@pytest.mark.req("RF-IN-09")
@pytest.mark.owasp("A09")
def test_el_log_lleva_el_sqlstate_sin_el_texto_de_postgresql(
    engine: AsyncEngine, captured_logs
) -> None:
    _raised_in_block(engine, "KZF08", "RN-F-08: el histórico solo nace de un documento aprobado.")

    output = captured_logs.getvalue()
    assert '"sqlstate": "KZF08"' in output
    assert '"slug": "historico-no-modificable"' in output
    assert "Construcciones Ruiz" not in output
    assert "B12345674" not in output


@pytest.mark.req("RF-IN-09")
@pytest.mark.parametrize("sqlstate", ["KZF99", "23505"])
def test_un_sqlstate_sin_traduccion_sigue_como_error_de_la_base_de_datos(
    engine: AsyncEngine, sqlstate: str
) -> None:
    error = _raised_in_block(engine, sqlstate, "RN-F-07: el enlace no copia.")

    assert isinstance(error, DBAPIError)
    assert not isinstance(error, DatabaseRuleError)


@pytest.mark.req("RN-08")
def test_sin_etiqueta_de_regla_el_kzf08_es_del_historico(engine: AsyncEngine) -> None:
    # Un mensaje que no empieza por la etiqueta no decide nada por su texto.
    error = _raised_in_block(engine, "KZF08", f"{_ROW} RN-08: un documento aprobado")

    assert type(error) is HistoricalReadOnlyError


@pytest.mark.req("RN-08")
def test_la_etiqueta_se_lee_tambien_de_psycopg() -> None:
    class _Diagnostics:
        message_primary = "RN-08: un documento aprobado tiene su histórico."

    class _PsycopgError(Exception):
        diag = _Diagnostics()
        sqlstate = "KZF08"

    assert rule_of(InternalError("…", None, _PsycopgError())) == "RN-08"
