"""Cola de tareas de procrastinate en su propio esquema (ADR-026).

Revision ID: 0006_cola
Revises: 0005_documentos
Create Date: 2026-11-23

- **Esquema ``procrastinate``**, separado de ``public``. Sus tablas (tareas,
  eventos, workers y periódicas) son de la cola, no de negocio, y no llevan
  RLS: el worker tiene que ver las tareas de todas las cuentas para
  repartirlas. Separarlas en su esquema deja la regla de ``public`` intacta
  (toda tabla tiene RLS salvo la lista cerrada de ADR-024) y la prueba del
  catálogo sigue mirando solo ``public``; otra prueba fija qué hay en
  ``procrastinate``. Una tarea solo lleva identificadores (cuenta y
  documento), nunca nombres ni contenido.
- **El esquema es el de procrastinate 3.12.0**, copiado en
  ``alembic/procrastinate/schema-3.12.0.sql`` para que esta migración no
  cambie si se actualiza la biblioteca. Una prueba compara la copia con la
  versión instalada: al actualizar procrastinate, sus migraciones de esquema
  van en una migración nueva de Alembic.
- **``search_path`` fijo en sus funciones** (S2-01): se les fija
  ``procrastinate, pg_catalog, pg_temp``. Así funcionan llamadas desde la
  conexión de la app (que encola en su propia transacción, ADR-026) y una
  tabla temporal no las suplanta.
- **Permisos de ``kapataz_app``:** uso del esquema, lectura y escritura de sus
  tablas y uso de sus secuencias: es quien encola (la api) y quien procesa
  (el worker).

El esquema se crea con el propietario (``kapataz_owner``), dueño de la base de
datos, sin superusuario: el bloque de ``plpgsql`` del script ya tolera no
poder crear la extensión, que viene instalada.
"""

from collections.abc import Iterator, Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0006_cola"
down_revision: str | Sequence[str] | None = "0005_documentos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
SCHEMA = "procrastinate"
SCHEMA_SQL = Path(__file__).resolve().parents[1] / "procrastinate" / "schema-3.12.0.sql"


def split_statements(script: str) -> Iterator[str]:
    """Sentencias del script, para ejecutarlas una a una.

    El driver de la app (asyncpg) prepara cada sentencia y no admite varias
    juntas. Un ``;`` al final de línea cierra la sentencia salvo dentro de un
    cuerpo ``$$ … $$``. Se descartan las líneas que solo son comentario.
    """
    current: list[str] = []
    in_body = False
    for line in script.splitlines():
        if not current and (not line.strip() or line.lstrip().startswith("--")):
            continue
        current.append(line)
        if line.count("$$") % 2:
            in_body = not in_body
        if not in_body and line.rstrip().endswith(";"):
            yield "\n".join(current)
            current = []
    if any(line.strip() and not line.lstrip().startswith("--") for line in current):
        msg = "El script de procrastinate termina con una sentencia sin cerrar."
        raise ValueError(msg)


# Fija el search_path de todas las funciones y procedimientos del esquema.
_FIX_SEARCH_PATH = f"""
DO $$
DECLARE
    routine regprocedure;
BEGIN
    FOR routine IN SELECT p.oid::regprocedure FROM pg_catalog.pg_proc p
        WHERE p.pronamespace = '{SCHEMA}'::regnamespace
    LOOP
        EXECUTE format('ALTER ROUTINE %s SET search_path = {SCHEMA}, pg_catalog, pg_temp',
                       routine);
    END LOOP;
END
$$
"""


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    # El script crea sus objetos sin esquema: se crean en el primero del
    # search_path. Se cambia solo para esta parte y se devuelve el anterior.
    bind = op.get_bind()
    previous = bind.exec_driver_sql("SELECT current_setting('search_path')").scalar_one()
    op.execute(f"SELECT set_config('search_path', '{SCHEMA}, pg_catalog', true)")
    for statement in split_statements(SCHEMA_SQL.read_text(encoding="utf-8")):
        bind.exec_driver_sql(statement)
    op.execute(
        sa.text("SELECT set_config('search_path', :previous, true)").bindparams(previous=previous)
    )
    op.execute(_FIX_SEARCH_PATH)
    op.execute(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {APP_ROLE}")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {SCHEMA} TO {APP_ROLE}"
    )
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {SCHEMA} TO {APP_ROLE}")


def downgrade() -> None:
    # Con el esquema se van sus tablas, tipos, funciones, triggers y permisos.
    op.execute(f"DROP SCHEMA {SCHEMA} CASCADE")
