"""Tope de reencolados de una tarea atascada (S5-01, ADR-026).

Revision ID: 0016_tareas_atascadas
Revises: 0015_fragmentos_de_busqueda
Create Date: 2026-12-02

Una tarea queda atascada en ``doing`` si el worker muere a mitad (por ejemplo,
por falta de memoria). ``retry_stalled_jobs`` la vuelve a encolar, y sin tope
una tarea que siempre tumba al worker pararía la ingesta y el indexado de
todas las cuentas. Esta tabla cuenta cuántas veces se ha encontrado atascada
cada tarea; al pasar del tope, la tarea se da por fallida
(``infrastructure/queue/worker_app.py``).

- **Por qué una tabla:** ``attempts`` de procrastinate suma también los
  reintentos normales (los de la ingesta cuando la API de Claude no responde),
  y sus eventos no distinguen un reencolado por atasco de un reintento: los
  dos son ``deferred_for_retry``.
- **En el esquema ``procrastinate``**, junto a la cola: no es una tabla de
  negocio ni lleva datos de ninguna cuenta (solo el id de la tarea y un
  contador), y así no entra en la lista cerrada de tablas sin RLS de
  ``public`` (ADR-024). La prueba del esquema de la cola la incluye.
- **``ON DELETE CASCADE``** desde ``procrastinate_jobs``: el worker borra las
  tareas que terminan bien y el contador se va con ellas.
- **Permisos de ``kapataz_app``:** los mismos que sobre las tablas de la cola
  (lectura y escritura): el worker es quien cuenta.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0016_tareas_atascadas"
down_revision: str | Sequence[str] | None = "0015_fragmentos_de_busqueda"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
TABLE = "procrastinate.kapataz_stalled_jobs"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABLE} (
            job_id bigint PRIMARY KEY
                REFERENCES procrastinate.procrastinate_jobs (id) ON DELETE CASCADE,
            stalls integer NOT NULL CHECK (stalls > 0)
        )
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"DROP TABLE {TABLE}")
