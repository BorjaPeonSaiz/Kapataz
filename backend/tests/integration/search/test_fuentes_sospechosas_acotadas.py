"""La comprobación de documentos sospechosos, acotada como las consultas (S6-R-06, S6-14).

``SqlSuspiciousSources`` corre detrás de cada consulta del agente con lo que
devuelve la herramienta. Su transacción es ``READ ONLY`` y fija
``statement_timeout`` (``SET LOCAL``); si el tiempo se agota, el error sube y
la herramienta falla (fallo cerrado). Va en esta carpeta por ``approve``: un
documento aprobado con su histórico en una cuenta nueva.
"""

import asyncio
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from kapataz.infrastructure.persistence import suspicious_sources as module
from kapataz.infrastructure.persistence.billing_queries import QUERY_CANCELED, STATEMENT_TIMEOUT
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of
from kapataz.infrastructure.persistence.suspicious_sources import SqlSuspiciousSources
from tests.integration.conftest import APP_ROLE

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RN-05"), pytest.mark.owasp("LLM10")]

# SQLSTATE de una escritura en una transacción de solo lectura.
READ_ONLY_TRANSACTION = "25006"


@pytest.fixture
def engine(database) -> Iterator[AsyncEngine]:
    engine = database.engine(APP_ROLE)
    yield engine
    asyncio.run(engine.dispose())


def test_la_transaccion_es_de_solo_lectura_y_con_tiempo_maximo(engine, approve, monkeypatch):
    _, historical = approve()
    # En lugar de buscar el histórico, dice cómo está la transacción en ese momento.
    monkeypatch.setattr(
        module,
        "_SUSPICIOUS_CUSTOMER",
        text(
            "SELECT current_setting('transaction_read_only') = 'on' "
            f"AND current_setting('statement_timeout') = '{STATEMENT_TIMEOUT}'"
        ),
    )

    async def run() -> tuple[bool, str]:
        inside = await SqlSuspiciousSources(engine).any_suspicious(
            historical.tenant_id, documents=[], customers=[historical.customer_id]
        )
        async with engine.connect() as conn:
            after = (await conn.execute(text("SHOW statement_timeout"))).scalar_one()
        return inside, after

    inside, after = asyncio.run(run())

    assert inside
    # SET LOCAL: la conexión vuelve al pool sin el tiempo máximo.
    assert after != STATEMENT_TIMEOUT


def test_una_escritura_dentro_de_la_comprobacion_no_pasa(engine, approve, monkeypatch):
    _, historical = approve()
    monkeypatch.setattr(
        module,
        "_SUSPICIOUS_CUSTOMER",
        text("WITH gone AS (DELETE FROM chunks WHERE false RETURNING 1) SELECT true"),
    )

    with pytest.raises(DBAPIError) as raised:
        asyncio.run(
            SqlSuspiciousSources(engine).any_suspicious(
                historical.tenant_id, documents=[], customers=[historical.customer_id]
            )
        )

    assert sqlstate_of(raised.value) == READ_ONLY_TRANSACTION


def test_si_se_agota_el_tiempo_falla_y_no_dice_que_no(engine, approve, monkeypatch):
    """Fallo cerrado: un error, nunca ``False``; la herramienta falla con él."""
    _, historical = approve()
    monkeypatch.setattr(module, "STATEMENT_TIMEOUT", "20ms")
    # En FROM: dentro de un EXISTS, PostgreSQL no evalúa la lista de columnas.
    monkeypatch.setattr(module, "_SUSPICIOUS_CUSTOMER", text("SELECT true FROM pg_sleep(1)"))

    with pytest.raises(DBAPIError) as raised:
        asyncio.run(
            SqlSuspiciousSources(engine).any_suspicious(
                historical.tenant_id, documents=[], customers=[historical.customer_id]
            )
        )

    assert sqlstate_of(raised.value) == QUERY_CANCELED


def test_acotada_sigue_respondiendo_como_antes(engine, approve):
    document, historical = approve()

    async def run() -> tuple[bool, bool, bool]:
        sources = SqlSuspiciousSources(engine)
        return (
            await sources.any_suspicious(
                historical.tenant_id, documents=[document.id], customers=[historical.customer_id]
            ),
            await sources.any_suspicious(historical.tenant_id, documents=[uuid4()], customers=[]),
            await sources.any_suspicious(historical.tenant_id, documents=[], customers=[uuid4()]),
        )

    # Un documento aprobado sin contenido sospechoso no marca nada.
    assert asyncio.run(run()) == (False, False, False)
