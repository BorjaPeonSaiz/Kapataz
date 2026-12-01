"""La migración 0006 crea la cola con una copia fija del esquema de procrastinate (ADR-026).

Si se actualiza procrastinate, esta prueba falla hasta que sus migraciones de
esquema vayan en una migración nueva de Alembic y se copie el esquema nuevo.
"""

import importlib.util
from importlib.resources import files
from pathlib import Path

import procrastinate
import pytest

MIGRATION = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "20261123_0006_cola.py"


def _migration():
    spec = importlib.util.spec_from_file_location("migration_0006", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.infra("la copia del esquema de la cola sigue a la versión instalada de procrastinate")
def test_la_copia_del_esquema_es_la_de_la_version_instalada():
    migration = _migration()
    installed = files(procrastinate).joinpath("sql", "schema.sql").read_text(encoding="utf-8")

    assert migration.SCHEMA_SQL.name == f"schema-{procrastinate.__version__}.sql"
    copy = migration.SCHEMA_SQL.read_text(encoding="utf-8")
    assert copy.replace("\r\n", "\n") == installed.replace("\r\n", "\n")


@pytest.mark.infra("troceo del esquema de la cola en sentencias para asyncpg")
def test_el_script_se_trocea_respetando_los_cuerpos_de_las_funciones():
    split = _migration().split_statements
    script = (
        "-- comentario\n"
        "CREATE TABLE t (id int);\n"
        "\n"
        "CREATE FUNCTION f() RETURNS void LANGUAGE plpgsql AS $$\n"
        "BEGIN\n"
        "    PERFORM 1;\n"
        "END;\n"
        "$$;\n"
        "CREATE INDEX i ON t (id);\n"
    )

    statements = list(split(script))

    assert [statement.split()[1] for statement in statements] == ["TABLE", "FUNCTION", "INDEX"]
    assert "PERFORM 1;" in statements[1]
    with pytest.raises(ValueError, match="sin cerrar"):
        list(split("CREATE TABLE t (id int)\n"))


@pytest.mark.infra("troceo del esquema de la cola en sentencias para asyncpg")
def test_el_esquema_real_se_trocea_entero():
    migration = _migration()
    statements = list(migration.split_statements(migration.SCHEMA_SQL.read_text(encoding="utf-8")))
    assert len(statements) > 20
    assert all(statement.rstrip().endswith(";") for statement in statements)
