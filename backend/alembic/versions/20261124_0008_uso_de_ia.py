"""Uso de IA por cuenta: una fila por petición a Claude (ADR-028, RF-UC-01, LLM10).

Revision ID: 0008_uso_de_ia
Revises: 0007_ajustes_de_plataforma
Create Date: 2026-11-24

- **``ai_usage``**: la cuenta, el documento (si la petición es de la
  ingesta), la ruta, el modelo, los tokens de entrada, de salida y de las dos
  partidas del caché, y cuándo empezó y terminó. Nada del prompt, del
  documento ni de la respuesta, ni datos personales.
- **Reserva antes de la petición:** la fila nace ``pending`` con los tokens que
  reserva (el tope de salida) y sin uso; se cierra ``completed`` o ``failed``
  con lo que informa la API. Los ``CHECK`` lo atan: sin hora de fin mientras
  está en curso, y con ella al cerrarse.
- **Aislamiento (ADR-024):** RLS con la política ``tenant_isolation`` y clave
  foránea compuesta ``(tenant_id, source_document_id)``. Si algún día se
  borra un documento, la fila se queda sin él (``SET NULL`` solo de esa
  columna): el gasto sigue contando.
- **Índice** ``(tenant_id, started_at)``: el límite suma el uso del mes de la
  cuenta antes de cada petición. Otro ``(tenant_id, source_document_id)`` para
  la clave foránea.
- **Permisos de ``kapataz_app``:** ``SELECT``, ``INSERT`` y ``UPDATE`` solo de
  las columnas que cierran la petición; sin ``DELETE``. ``TRUNCATE``
  rechazado con ``KZF00``, como el resto de tablas de negocio con datos que
  no se pueden perder.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_uso_de_ia"
down_revision: str | Sequence[str] | None = "0007_ajustes_de_plataforma"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
_SETTLE_COLUMNS = (
    "status",
    "model",
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "finished_at",
)
_USAGE_COLUMNS = _SETTLE_COLUMNS[2:6]


def upgrade() -> None:
    op.create_table(
        "ai_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), nullable=True),
        sa.Column("route", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("reserved_tokens", sa.Integer(), nullable=False),
        *(
            sa.Column(column, sa.Integer(), server_default=sa.text("0"), nullable=False)
            for column in _USAGE_COLUMNS
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "route IN ('chat', 'clasificacion', 'extraccion')", name=op.f("ck_ai_usage_route")
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'failed')", name=op.f("ck_ai_usage_status")
        ),
        sa.CheckConstraint(
            "char_length(model) BETWEEN 1 AND 100", name=op.f("ck_ai_usage_model_length")
        ),
        sa.CheckConstraint(
            "reserved_tokens >= 0 AND input_tokens >= 0 AND output_tokens >= 0 "
            "AND cache_creation_input_tokens >= 0 AND cache_read_input_tokens >= 0",
            name=op.f("ck_ai_usage_tokens_not_negative"),
        ),
        sa.CheckConstraint(
            "(status = 'pending') = (finished_at IS NULL)", name=op.f("ck_ai_usage_finished")
        ),
        sa.CheckConstraint(
            "status <> 'pending' OR (model IS NULL AND input_tokens = 0 AND output_tokens = 0 "
            "AND cache_creation_input_tokens = 0 AND cache_read_input_tokens = 0)",
            name=op.f("ck_ai_usage_pending_without_usage"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_ai_usage_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name="fk_ai_usage_source_document",
            ondelete="SET NULL (source_document_id)",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage")),
    )
    op.create_index("ix_ai_usage_tenant_id_started_at", "ai_usage", ["tenant_id", "started_at"])
    op.create_index(
        "ix_ai_usage_tenant_id_source_document_id",
        "ai_usage",
        ["tenant_id", "source_document_id"],
    )
    # Sin FORCE, como en la 0003 y la 0005: el propietario no queda filtrado.
    op.execute("ALTER TABLE public.ai_usage ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON public.ai_usage "
        f"USING (tenant_id = {_CURRENT_TENANT}) "
        f"WITH CHECK (tenant_id = {_CURRENT_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON public.ai_usage TO {APP_ROLE}")
    op.execute(f"GRANT UPDATE ({', '.join(_SETTLE_COLUMNS)}) ON public.ai_usage TO {APP_ROLE}")
    op.execute(
        "CREATE TRIGGER ai_usage_reject_truncate BEFORE TRUNCATE ON public.ai_usage "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.reject_truncate_of_fiscal_table()"
    )


def downgrade() -> None:
    # La política, el trigger y los índices se van con la tabla.
    op.execute(f"REVOKE ALL ON public.ai_usage FROM {APP_ROLE}")
    op.drop_index("ix_ai_usage_tenant_id_source_document_id", table_name="ai_usage")
    op.drop_index("ix_ai_usage_tenant_id_started_at", table_name="ai_usage")
    op.drop_table("ai_usage")
