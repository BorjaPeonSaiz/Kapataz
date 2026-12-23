"""Rol propio del worker de la voz y transcripciones sin WAL (Bloque 9, S9-01 y S9-04).

- **Permisos de ``kapataz_voice``** (S9-01), el rol de ``kapataz-voz``. Lo crea
  ``deploy/postgres-init/10-roles.sh``, sin ``BYPASSRLS``, como el de la app;
  aquí recibe solo lo que usa el worker de la voz:

  - ``transcriptions``: ``SELECT`` de todas las columnas **menos el texto** y
    ``UPDATE`` del estado, el texto, el motivo y la hora de fin. Ni
    ``INSERT``, ni ``DELETE``, ni ``delivered_at``. RLS lo sigue aislando por
    cuenta, y aunque fije cualquier cuenta no puede leer lo que han dictado
    otros: solo escribirlo.
  - ``procrastinate``: tomar y terminar tareas (``SELECT``, ``DELETE`` y
    ``UPDATE`` de su estado en ``procrastinate_jobs``), registrarse y latir
    en ``procrastinate_workers``, los eventos que escriben los triggers, y
    desligar las periódicas de una tarea que se borra. **No encola nada**:
    sin ``INSERT`` en ``procrastinate_jobs`` ni en
    ``procrastinate_periodic_defers`` (``build_voice_procrastinate_app`` no
    tiene periódicas).
  - Ninguna otra tabla de ``public``.

- **``transcriptions`` pasa a ``UNLOGGED``** (S9-04): el texto dictado no entra
  en el WAL, ni en su archivado ni en una réplica. Si PostgreSQL se cae, la
  tabla se vacía: se pierden las transcripciones en curso (el usuario vuelve a
  dictar) y el recuento del tope diario de ese día (aceptado, Borja,
  23/12/2026). ``deploy/backup-db.sh`` copia con ``--no-unlogged-table-data``.

**Vuelta atrás.** Retira los permisos de ``kapataz_voice`` (el rol se queda: no
es de las migraciones) y devuelve la tabla al WAL.

Revision ID: 0027_rol_de_la_voz
Revises: 0026_transcripciones
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0027_rol_de_la_voz"
down_revision: str | Sequence[str] | None = "0026_transcripciones"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VOICE_ROLE = "kapataz_voice"
QUEUE_SCHEMA = "procrastinate"
_TABLE = "public.transcriptions"
# Todas menos ``text``: el worker no necesita leer lo transcrito.
_READABLE = (
    "id",
    "tenant_id",
    "user_id",
    "status",
    "duration_ms",
    "created_at",
    "failure",
    "finished_at",
    "delivered_at",
)
_WRITABLE = ("status", "text", "failure", "finished_at")

# Lo que hace el worker de procrastinate 3.12 sin encolar (schema-3.12.0.sql):
# procrastinate_fetch_job_v2 y procrastinate_finish_job_v1 (con y sin borrar la
# tarea), la lista de las que hay que abortar, el registro, el latido y la poda
# de workers, los eventos de sus triggers y procrastinate_unlink_periodic_defers_v1
# al borrar una tarea. Las claves foráneas las comprueba el propietario.
_QUEUE_GRANTS = (
    "GRANT SELECT, DELETE ON procrastinate.procrastinate_jobs TO {role}",
    (
        "GRANT UPDATE (status, worker_id, abort_requested, attempts) "
        "ON procrastinate.procrastinate_jobs TO {role}"
    ),
    "GRANT SELECT, INSERT, DELETE ON procrastinate.procrastinate_workers TO {role}",
    "GRANT UPDATE (last_heartbeat) ON procrastinate.procrastinate_workers TO {role}",
    "GRANT INSERT ON procrastinate.procrastinate_events TO {role}",
    "GRANT USAGE ON SEQUENCE procrastinate.procrastinate_events_id_seq TO {role}",
    (
        "GRANT SELECT (job_id), UPDATE (job_id) ON procrastinate.procrastinate_periodic_defers "
        "TO {role}"
    ),
)


def upgrade() -> None:
    op.execute(f"ALTER TABLE {_TABLE} SET UNLOGGED")
    op.execute(f"GRANT SELECT ({', '.join(_READABLE)}) ON {_TABLE} TO {VOICE_ROLE}")
    op.execute(f"GRANT UPDATE ({', '.join(_WRITABLE)}) ON {_TABLE} TO {VOICE_ROLE}")
    op.execute(f"GRANT USAGE ON SCHEMA {QUEUE_SCHEMA} TO {VOICE_ROLE}")
    for grant in _QUEUE_GRANTS:
        op.execute(grant.format(role=VOICE_ROLE))


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA {QUEUE_SCHEMA} FROM {VOICE_ROLE}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA {QUEUE_SCHEMA} FROM {VOICE_ROLE}")
    op.execute(f"REVOKE ALL ON SCHEMA {QUEUE_SCHEMA} FROM {VOICE_ROLE}")
    op.execute(f"REVOKE ALL ON {_TABLE} FROM {VOICE_ROLE}")
    op.execute(f"ALTER TABLE {_TABLE} SET LOGGED")
