"""Fragmentos de búsqueda de las facturas emitidas con la app (ADR-007, «Bloque 8»).

Revision ID: 0024_fragmentos_de_facturas
Revises: 0023_rectificativas
Create Date: 2026-12-17

Fase 2.8a del Bloque 8 (propuesta 02, aprobada por Borja el 16/12/2026).
Termina de aplicar el ajuste 4 de ADR-007: después del histórico y de los
presupuestos, el cuarto origen de un fragmento son las facturas que emite la app.

- **``chunks.invoice_id`` sin clave foránea.** Las facturas son núcleo fiscal
  (ADR-017), y ``test_historico_separado`` impide que una tabla de fuera las
  apunte. No quedan fragmentos huérfanos, porque una emitida no se borra; el
  vaciado de un espacio de demostración tendrá que borrar los suyos aparte.
- Un fragmento sale de **uno** de los cuatro orígenes (``one_document``), y
  ``uq_chunks_position`` cuenta también el nuevo. Una factura es de clase
  ``factura``, igual que una del histórico (``document_kind``).
- Qué facturas se indexan (las completas, las finales y la rectificativa que
  las sustituye) lo decide el indexado, no la base de datos.

Las facturas emitidas antes de esta migración no se indexan solas: las recoge
``kapataz-admin reindex``.

La vuelta atrás borra los fragmentos de facturas (son datos derivados).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024_fragmentos_de_facturas"
down_revision: str | Sequence[str] | None = "0023_rectificativas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ONE_DOCUMENT = op.f("ck_chunks_one_document")
_DOCUMENT_KIND = op.f("ck_chunks_document_kind")
_POSITION = "uq_chunks_position"
_KINDS = "document_kind IN ('factura', 'presupuesto') AND (document_kind = 'factura') = "


def upgrade() -> None:
    op.add_column("chunks", sa.Column("invoice_id", sa.Uuid(), nullable=True))
    op.drop_constraint(_ONE_DOCUMENT, "chunks", type_="check")
    op.create_check_constraint(
        _ONE_DOCUMENT,
        "chunks",
        "num_nonnulls(historical_invoice_id, historical_quote_id, quote_version_id, "
        "invoice_id) = 1",
    )
    op.drop_constraint(_DOCUMENT_KIND, "chunks", type_="check")
    op.create_check_constraint(
        _DOCUMENT_KIND,
        "chunks",
        f"{_KINDS}(historical_invoice_id IS NOT NULL OR invoice_id IS NOT NULL)",
    )
    _replace_position(
        "tenant_id",
        "historical_invoice_id",
        "historical_quote_id",
        "quote_version_id",
        "invoice_id",
        "line_position",
    )
    # Para sustituir los fragmentos de una factura al reindexarla.
    op.create_index("ix_chunks_tenant_id_invoice_id", "chunks", ["tenant_id", "invoice_id"])


def downgrade() -> None:
    op.execute("DELETE FROM public.chunks WHERE invoice_id IS NOT NULL")
    op.drop_index("ix_chunks_tenant_id_invoice_id", table_name="chunks")
    _replace_position(
        "tenant_id",
        "historical_invoice_id",
        "historical_quote_id",
        "quote_version_id",
        "line_position",
    )
    op.drop_constraint(_DOCUMENT_KIND, "chunks", type_="check")
    op.create_check_constraint(
        _DOCUMENT_KIND, "chunks", f"{_KINDS}(historical_invoice_id IS NOT NULL)"
    )
    op.drop_constraint(_ONE_DOCUMENT, "chunks", type_="check")
    op.drop_column("chunks", "invoice_id")
    op.create_check_constraint(
        _ONE_DOCUMENT,
        "chunks",
        "num_nonnulls(historical_invoice_id, historical_quote_id, quote_version_id) = 1",
    )


def _replace_position(*columns: str) -> None:
    op.drop_constraint(_POSITION, "chunks", type_="unique")
    op.create_unique_constraint(
        _POSITION, "chunks", list(columns), postgresql_nulls_not_distinct=True
    )
