"""Transcripciones de la voz del chat (Bloque 9, fase 2.1; ADR-011, D4 y D7).

- **``transcriptions``**: una por audio dictado. Cuenta, usuario, estado
  (``queued``, ``running``, ``done``, ``failed`` o ``cancelled``), duración del
  audio, texto (solo de una terminada y hasta entregarlo, RF-VO-03), motivo del
  fallo y horas. El audio nunca entra aquí: espera en el tmpfs (D3).
- **Una en curso por usuario** (D7): índice único parcial ``(tenant_id,
  user_id)`` de las que están en cola o en curso. Dos pestañas que suben a la
  vez no pasan las dos, aunque la app ya lo compruebe antes.
- **Tope diario y limpieza:** índice ``(tenant_id, created_at)``.
- Los estados, el texto, el motivo y las horas se atan con ``CHECK``.
- **Usuario de la cuenta o de su padre** (en la demostración dicta el de la
  cuenta padre): trigger ``check_user_of_account`` (``KZA02``, 0021). Si se
  borra el usuario, sus transcripciones caen en cascada.

Aislamiento (ADR-024): ``tenant_id`` y la política ``tenant_isolation`` sin
``FORCE``. Permisos de ``kapataz_app``: ``SELECT``, ``INSERT``, ``DELETE`` (la
limpieza) y ``UPDATE`` solo de lo que cambia (estado, texto, motivo y horas).

**Vuelta atrás.** Borra la tabla: solo guarda estados y texto de vida corta.

Revision ID: 0026_transcripciones
Revises: 0025_cantidad_corregida
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026_transcripciones"
down_revision: str | Sequence[str] | None = "0025_cantidad_corregida"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
_TABLE = "transcriptions"
_STATUSES = ("queued", "running", "done", "failed", "cancelled")
_FAILURES = ("no-se-ha-entendido", "fallo-de-transcripcion")
_ACTIVE = "status IN ('queued', 'running')"
# MAX_TEXT_LENGTH del dominio, el mismo tope que un mensaje del chat.
MAX_TEXT = 4000


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(f"'{value}'" for value in values)})"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(length=MAX_TEXT), nullable=True),
        sa.Column("failure", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_in("status", _STATUSES), name=op.f("ck_transcriptions_status")),
        sa.CheckConstraint(
            "duration_ms BETWEEN 500 AND 60000", name=op.f("ck_transcriptions_duration_ms")
        ),
        sa.CheckConstraint("text IS NULL OR status = 'done'", name=op.f("ck_transcriptions_text")),
        sa.CheckConstraint(
            f"(failure IS NULL AND status <> 'failed') "
            f"OR (status = 'failed' AND failure IS NOT NULL AND {_in('failure', _FAILURES)})",
            name=op.f("ck_transcriptions_failure"),
        ),
        sa.CheckConstraint(
            f"(finished_at IS NULL) = ({_ACTIVE}) "
            "AND (finished_at IS NULL OR finished_at >= created_at)",
            name=op.f("ck_transcriptions_finished_at"),
        ),
        sa.CheckConstraint(
            "delivered_at IS NULL OR (status IN ('done', 'failed') "
            "AND delivered_at >= finished_at)",
            name=op.f("ck_transcriptions_delivered_at"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_transcriptions_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_transcriptions_user", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcriptions")),
    )
    op.create_index("ix_transcriptions_tenant_id_created_at", _TABLE, ["tenant_id", "created_at"])
    op.create_index(
        "uq_transcriptions_active_user",
        _TABLE,
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE),
    )
    op.execute(f"ALTER TABLE public.{_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON public.{_TABLE} "
        f"USING (tenant_id = {_CURRENT_TENANT}) "
        f"WITH CHECK (tenant_id = {_CURRENT_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT, DELETE ON public.{_TABLE} TO {APP_ROLE}")
    op.execute(
        f"GRANT UPDATE (status, text, failure, finished_at, delivered_at) "
        f"ON public.{_TABLE} TO {APP_ROLE}"
    )
    # AFTER, para que RLS rechace antes una fila de otra cuenta (como en 0021).
    op.execute(
        f"CREATE TRIGGER {_TABLE}_check_user AFTER INSERT OR UPDATE OF tenant_id, user_id "
        f"ON public.{_TABLE} FOR EACH ROW EXECUTE FUNCTION public.check_user_of_account()"
    )


def downgrade() -> None:
    op.drop_table(_TABLE)
