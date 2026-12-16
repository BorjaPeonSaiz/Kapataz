"""Fragmentos de búsqueda de los presupuestos de la app (ADR-007, «Bloque 7»).

Revision ID: 0020_fragmentos_de_presupuestos
Revises: 0019_presupuestos
Create Date: 2026-12-15

Fase 2.6 del Bloque 7 (decisión D10, aprobada por Borja el 10/12/2026). Hasta
aquí ``chunks`` solo salía del histórico importado.

- **``chunks.quote_version_id``:** el tercer origen de un fragmento. Es la
  **versión** enviada y no el presupuesto: una versión enviada no cambia
  (``KZQ02``), así que el texto y los importes del fragmento tampoco. Solo se
  indexa la última enviada; lo decide el indexado, no la base de datos.
- Un fragmento sale de **uno** de los tres orígenes (``one_document``), y
  ``uq_chunks_position`` cuenta también el nuevo.
- Clave compuesta ``(tenant_id, quote_version_id)`` (ADR-024) con ``ON DELETE
  CASCADE``. No lleva el cliente, a diferencia de las del histórico: el cliente
  de un presupuesto no cambia nunca (``KZQ01``), así que no hay nada que
  arrastrar.
- ``quote_versions`` no es parte del núcleo fiscal (ADR-017): la guarda
  ``test_historico_separado`` sigue igual. Los fragmentos de las facturas
  emitidas (Bloque 8) no podrán usar una clave foránea.

Los presupuestos enviados antes de esta migración no se indexan solos: los
recoge ``kapataz-admin reindex``.

La vuelta atrás borra los fragmentos de presupuestos (son datos derivados).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_fragmentos_de_presupuestos"
down_revision: str | Sequence[str] | None = "0019_presupuestos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ONE_DOCUMENT = op.f("ck_chunks_one_document")
_POSITION = "uq_chunks_position"


def upgrade() -> None:
    op.add_column("chunks", sa.Column("quote_version_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_chunks_quote_version",
        "chunks",
        "quote_versions",
        ["tenant_id", "quote_version_id"],
        ["tenant_id", "id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(_ONE_DOCUMENT, "chunks", type_="check")
    op.create_check_constraint(
        _ONE_DOCUMENT,
        "chunks",
        "num_nonnulls(historical_invoice_id, historical_quote_id, quote_version_id) = 1",
    )
    _replace_position(
        "tenant_id",
        "historical_invoice_id",
        "historical_quote_id",
        "quote_version_id",
        "line_position",
    )
    # Para el borrado en cascada y para sustituir los fragmentos al reindexar.
    op.create_index(
        "ix_chunks_tenant_id_quote_version_id", "chunks", ["tenant_id", "quote_version_id"]
    )


def downgrade() -> None:
    op.execute("DELETE FROM public.chunks WHERE quote_version_id IS NOT NULL")
    op.drop_index("ix_chunks_tenant_id_quote_version_id", table_name="chunks")
    _replace_position("tenant_id", "historical_invoice_id", "historical_quote_id", "line_position")
    op.drop_constraint(_ONE_DOCUMENT, "chunks", type_="check")
    op.drop_constraint("fk_chunks_quote_version", "chunks", type_="foreignkey")
    op.drop_column("chunks", "quote_version_id")
    op.create_check_constraint(
        _ONE_DOCUMENT, "chunks", "num_nonnulls(historical_invoice_id, historical_quote_id) = 1"
    )


def _replace_position(*columns: str) -> None:
    op.drop_constraint(_POSITION, "chunks", type_="unique")
    op.create_unique_constraint(
        _POSITION, "chunks", list(columns), postgresql_nulls_not_distinct=True
    )
