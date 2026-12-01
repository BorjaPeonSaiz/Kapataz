"""search_path sin public en las funciones de public (segunda revisión del Bloque 2).

Revision ID: 0013_search_path_sin_public
Revises: 0012_contrasena_verificacion
Create Date: 2026-11-30

Desde S2-01 (0003), toda función de ``public`` fija
``search_path = pg_catalog, public, pg_temp`` y nombra sus tablas con el
esquema. La segunda revisión de seguridad del Bloque 2 propuso quitar
``public``: si todo va con esquema, sobra. Aunque ``pg_catalog`` vaya
delante, una función o un operador creado en ``public`` con tipos de argumento
más ajustados puede ganar la resolución de sobrecargas (el caso de
CVE-2018-1058); sin ``public`` en la ruta, no es candidato. Hoy nadie salvo el
propietario puede crear objetos en ``public`` (``10-roles.sh``); esto cierra
la vía también si un día cambia. Se comprobó antes, sobre el
catálogo, que ningún cuerpo nombra sin esquema una tabla, vista, secuencia o
función de ``public``, y que no hay tipos propios en ``public``.

Se cambia con ``ALTER FUNCTION … SET search_path``, sin reescribir cuerpos:
todas las funciones de ``public`` que no son de una extensión (pgvector se
queda como está). Las de la cola (``procrastinate``, 0006) no se tocan: son
de la biblioteca, nombran sus objetos sin esquema y ya fijan
``procrastinate, pg_catalog, pg_temp``.

Una función nueva debe fijar ya ``pg_catalog, pg_temp``: lo comprueba
``tests/integration/persistence/test_search_path_triggers.py``.

Vuelta atrás: vuelven a ``pg_catalog, public, pg_temp``.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_search_path_sin_public"
down_revision: str | Sequence[str] | None = "0012_contrasena_verificacion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_search_path(search_path: str) -> str:
    return f"""
DO $$
DECLARE
    routine regprocedure;
BEGIN
    FOR routine IN SELECT p.oid::regprocedure FROM pg_catalog.pg_proc p
        WHERE p.pronamespace = 'public'::regnamespace
        AND NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_depend d
            WHERE d.classid = 'pg_catalog.pg_proc'::regclass
            AND d.objid = p.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER ROUTINE %s SET search_path = {search_path}', routine);
    END LOOP;
END
$$
"""


def upgrade() -> None:
    op.execute(_set_search_path("pg_catalog, pg_temp"))


def downgrade() -> None:
    op.execute(_set_search_path("pg_catalog, public, pg_temp"))
