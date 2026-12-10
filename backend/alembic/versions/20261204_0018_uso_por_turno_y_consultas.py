"""Uso de IA por turno del agente e índices de las consultas del chat (Bloque 6, fase 2.1).

Revision ID: 0018_uso_por_turno_y_consultas
Revises: 0017_agente
Create Date: 2026-12-04

- **``ai_usage.agent_run_id``** (ADR-028): cada petición del chat apunta al
  turno del agente que la hizo, para medir el coste por consulta. ``uuid`` con
  NULL: la ingesta no tiene turno. Clave compuesta ``(tenant_id,
  agent_run_id)`` hacia ``agent_runs``, como todas las de la 0017, con ``ON
  DELETE SET NULL (agent_run_id)``: si algún día se borra la traza, el uso se
  queda sin ella, conserva ``tenant_id`` y sigue contando para el límite. Se
  escribe al insertar (``MeteredLlm``): ``kapataz_app`` ya tiene ``INSERT``
  sobre la tabla entera y no gana ningún ``UPDATE``.
- **Índices de las consultas** (``BillingQueries``, ADR-017; EXPLAIN en
  ``docs/02-arquitectura.md``): las herramientas de lectura filtran por fecha
  de emisión y por el concepto de las líneas, en tablas que crecen.
  - ``(tenant_id, issue_date)`` en ``invoices``, ``historical_invoices`` y
    ``historical_quotes``, y ``(tenant_id, created_at)`` en ``quotes``.
  - Texto en español sin acentos (``public.kapataz_es``, la configuración de
    la búsqueda, migración 0015) sobre ``invoice_lines.description`` y
    ``historical_lines.description``, con GIN, para ``precio_habitual``. La
    expresión es la de ``billing_queries.description_vector``: si cambia en
    un sitio y no en el otro, PostgreSQL deja de usar el índice.

Sin cambios de permisos ni de RLS: las tablas ya tienen su política.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_uso_por_turno_y_consultas"
down_revision: str | Sequence[str] | None = "0017_agente"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEXT_SEARCH_CONFIG = "public.kapataz_es"

_DATE_INDEXES = (
    ("ix_invoices_tenant_id_issue_date", "invoices", ["tenant_id", "issue_date"]),
    (
        "ix_historical_invoices_tenant_id_issue_date",
        "historical_invoices",
        ["tenant_id", "issue_date"],
    ),
    (
        "ix_historical_quotes_tenant_id_issue_date",
        "historical_quotes",
        ["tenant_id", "issue_date"],
    ),
    ("ix_quotes_tenant_id_created_at", "quotes", ["tenant_id", "created_at"]),
)
_TEXT_INDEXES = (
    ("ix_invoice_lines_description_search", "invoice_lines"),
    ("ix_historical_lines_description_search", "historical_lines"),
)


def upgrade() -> None:
    op.add_column("ai_usage", sa.Column("agent_run_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_ai_usage_agent_run",
        "ai_usage",
        "agent_runs",
        ["tenant_id", "agent_run_id"],
        ["tenant_id", "id"],
        ondelete="SET NULL (agent_run_id)",
    )
    op.create_index("ix_ai_usage_tenant_id_agent_run_id", "ai_usage", ["tenant_id", "agent_run_id"])
    for name, table, columns in _DATE_INDEXES:
        op.create_index(name, table, columns)
    for name, table in _TEXT_INDEXES:
        op.execute(
            f"CREATE INDEX {name} ON public.{table} "
            f"USING gin (to_tsvector('{TEXT_SEARCH_CONFIG}'::regconfig, description))"
        )


def downgrade() -> None:
    for name, table in reversed(_TEXT_INDEXES):
        op.drop_index(name, table_name=table)
    for name, table, _ in reversed(_DATE_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_index("ix_ai_usage_tenant_id_agent_run_id", table_name="ai_usage")
    op.drop_constraint("fk_ai_usage_agent_run", "ai_usage", type_="foreignkey")
    op.drop_column("ai_usage", "agent_run_id")
