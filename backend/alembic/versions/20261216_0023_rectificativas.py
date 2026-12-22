"""Rectificativas que saben qué línea corrigen y con su propio destinatario (RF-FA-04, RN-F-03).

- **``invoice_lines.rectified_invoice_id`` y ``rectified_position``:** en una
  rectificativa por diferencias, la línea que corrige cada una. Sin ellas, una
  segunda corrección de la misma línea restaría otra vez lo ya corregido. La
  clave foránea exige que la línea exista, en la misma cuenta.
- **``ck_invoices_works_recipient``:** el borrador de una rectificativa guarda
  el destinatario y la vivienda de la factura que corrige también si cita un
  presupuesto. Los demás borradores de un presupuesto siguen sin duplicarlos.

No toca ninguna fila.

**Vuelta atrás.** Falla si ya hay una línea que dice cuál corrige o un borrador
de rectificativa con su destinatario: el esquema anterior no los sabe guardar.

Revision ID: 0023_rectificativas
Revises: 0022_fecha_de_expedicion
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023_rectificativas"
down_revision: str | Sequence[str] | None = "0022_fecha_de_expedicion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_invoices_works_recipient"
_ISSUED = (
    "(status = 'issued' AND recipient_type IS NOT NULL "
    "AND (recipient_type = 'business' OR dwelling_over_two_years IS NOT NULL))"
)
_NO_OWN_RECIPIENT = "(recipient_type IS NULL AND dwelling_over_two_years IS NULL)"
_BEFORE = f"(status = 'draft' AND (quote_version_id IS NULL OR {_NO_OWN_RECIPIENT})) OR {_ISSUED}"
_AFTER = (
    "(status = 'draft' AND (quote_version_id IS NULL OR correction_type IS NOT NULL "
    f"OR {_NO_OWN_RECIPIENT})) OR {_ISSUED}"
)

_DOWNGRADE_GUARD = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.invoice_lines WHERE rectified_invoice_id IS NOT NULL)
       OR EXISTS (SELECT 1 FROM public.invoices
                  WHERE status = 'draft' AND quote_version_id IS NOT NULL
                    AND NOT {_NO_OWN_RECIPIENT}) THEN
        RAISE EXCEPTION 'La 0023 no se deshace: hay rectificativas que se perderían'
            USING ERRCODE = 'KZF00';
    END IF;
END
$$
"""


def _replace_check(condition: str) -> None:
    op.drop_constraint(op.f(_CHECK), "invoices", type_="check")
    op.create_check_constraint(op.f(_CHECK), "invoices", condition)


def upgrade() -> None:
    op.add_column("invoice_lines", sa.Column("rectified_invoice_id", sa.Uuid(), nullable=True))
    op.add_column("invoice_lines", sa.Column("rectified_position", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_invoice_lines_rectified"),
        "invoice_lines",
        "(rectified_invoice_id IS NULL) = (rectified_position IS NULL) "
        "AND (rectified_invoice_id IS NULL OR origin IS NULL)",
    )
    op.create_foreign_key(
        "fk_invoice_lines_rectified",
        "invoice_lines",
        "invoice_lines",
        ["tenant_id", "rectified_invoice_id", "rectified_position"],
        ["tenant_id", "invoice_id", "position"],
    )
    op.create_index(
        "ix_invoice_lines_rectified",
        "invoice_lines",
        ["tenant_id", "rectified_invoice_id", "rectified_position"],
        postgresql_where=sa.text("rectified_invoice_id IS NOT NULL"),
    )
    _replace_check(_AFTER)


def downgrade() -> None:
    op.execute(_DOWNGRADE_GUARD)
    _replace_check(_BEFORE)
    op.drop_index("ix_invoice_lines_rectified", table_name="invoice_lines")
    op.drop_constraint("fk_invoice_lines_rectified", "invoice_lines", type_="foreignkey")
    op.drop_constraint(op.f("ck_invoice_lines_rectified"), "invoice_lines", type_="check")
    op.drop_column("invoice_lines", "rectified_position")
    op.drop_column("invoice_lines", "rectified_invoice_id")
