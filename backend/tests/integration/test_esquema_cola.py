"""Qué hay fuera de ``public``: solo la cola de procrastinate, y nada de negocio (ADR-024, ADR-026).

Las pruebas del catálogo exigen RLS en toda tabla de ``public`` salvo la lista
cerrada. La cola vive en su propio esquema (migración 0006) y sus tablas no
llevan RLS: el worker reparte las tareas de todas las cuentas. Esta prueba
fija que ese esquema solo tiene las tablas de procrastinate y que no aparece
ningún otro esquema con tablas, para que nadie esquive RLS creando una tabla de
negocio fuera de ``public``. La única tabla propia de Kapataz en ese esquema es
el contador de reencolados de las tareas atascadas (migración 0016, S5-01):
el id de la tarea y un número, sin datos de ninguna cuenta.
"""

import asyncio

import pytest
from sqlalchemy import text

from tests.integration.conftest import APP_ROLE, OWNER_ROLE

QUEUE_SCHEMA = "procrastinate"
QUEUE_TABLES = frozenset(
    {
        "procrastinate_jobs",
        "procrastinate_events",
        "procrastinate_periodic_defers",
        "procrastinate_workers",
        "kapataz_stalled_jobs",
    }
)


def _rows(database, statement: str) -> list[tuple[object, ...]]:
    async def query() -> list[tuple[object, ...]]:
        engine = database.engine(OWNER_ROLE)
        try:
            async with engine.connect() as conn:
                return [tuple(row) for row in await conn.execute(text(statement))]
        finally:
            await engine.dispose()

    return asyncio.run(query())


@pytest.mark.req("RNF-13")
def test_fuera_de_public_solo_estan_las_tablas_de_la_cola(database):
    tables = _rows(
        database,
        "SELECT n.nspname, c.relname FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') "
        "AND n.nspname NOT IN ('public', 'pg_catalog', 'information_schema') "
        "AND n.nspname NOT LIKE 'pg\\_toast%' AND n.nspname NOT LIKE 'pg\\_temp%'",
    )
    assert {schema for schema, _ in tables} == {QUEUE_SCHEMA}
    assert {name for _, name in tables} == QUEUE_TABLES


@pytest.mark.infra("endurecimiento de las funciones de procrastinate (S2-01)")
def test_las_funciones_de_la_cola_fijan_su_search_path(database):
    routines = _rows(
        database,
        "SELECT p.proname, coalesce(array_to_string(p.proconfig, ','), '') "
        "FROM pg_proc p WHERE p.pronamespace = 'procrastinate'::regnamespace",
    )
    assert routines
    unfixed = [
        name
        for name, config in routines
        if "search_path=procrastinate, pg_catalog, pg_temp" not in str(config)
    ]
    assert unfixed == []


@pytest.mark.infra("permisos mínimos del rol de la app sobre la cola (ADR-026)")
def test_la_app_usa_la_cola_sin_ser_su_propietaria(database):
    [(usage, create, owner)] = _rows(
        database,
        f"SELECT has_schema_privilege('{APP_ROLE}', '{QUEUE_SCHEMA}', 'USAGE'), "
        f"has_schema_privilege('{APP_ROLE}', '{QUEUE_SCHEMA}', 'CREATE'), "
        f"(SELECT nspowner::regrole::text FROM pg_namespace WHERE nspname = '{QUEUE_SCHEMA}')",
    )
    assert usage is True
    assert create is False
    assert owner != APP_ROLE
    privileges = _rows(
        database,
        "SELECT c.relname, "
        + " AND ".join(
            f"has_table_privilege('{APP_ROLE}', c.oid, '{privilege}')"
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")
        )
        + ", "
        f"has_table_privilege('{APP_ROLE}', c.oid, 'TRUNCATE, REFERENCES, TRIGGER') "
        "FROM pg_class c WHERE c.relkind = 'r' "
        f"AND c.relnamespace = '{QUEUE_SCHEMA}'::regnamespace ORDER BY c.relname",
    )
    assert privileges == [(name, True, False) for name in sorted(QUEUE_TABLES)]
