"""Cantidad con la que queda una línea corregida por diferencias (RN-F-11, R8-B-01).

- **``invoice_lines.corrected_quantity``:** en la línea de una rectificativa por
  diferencias, la cantidad con la que queda la línea que corrige (cero si ese
  trabajo no se hizo). Sin ella, lo certificado de una línea del presupuesto
  seguía siendo lo emitido, y la fase final se precargaba con lo que la
  rectificativa ya había quitado. Falta en la de un anticipo, que se corrige
  por el importe cobrado.

No toca ninguna fila: las rectificativas anteriores siguen sin decir la
cantidad, como hasta ahora. Antes de la 1.0.0 no hay ninguna en producción.

**Vuelta atrás.** Falla si ya hay una línea con la cantidad corregida: el
esquema anterior no la sabe guardar.

Revision ID: 0025_cantidad_corregida
Revises: 0024_fragmentos_de_facturas
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_cantidad_corregida"
down_revision: str | Sequence[str] | None = "0024_fragmentos_de_facturas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_invoice_lines_corrected_quantity"

_DOWNGRADE_GUARD = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.invoice_lines WHERE corrected_quantity IS NOT NULL) THEN
        RAISE EXCEPTION 'La 0025 no se deshace: hay cantidades corregidas que se perderían'
            USING ERRCODE = 'KZF00';
    END IF;
END
$$
"""


def upgrade() -> None:
    op.add_column(
        "invoice_lines",
        sa.Column("corrected_quantity", sa.Numeric(precision=9, scale=3), nullable=True),
    )
    op.create_check_constraint(
        op.f(_CHECK),
        "invoice_lines",
        "corrected_quantity IS NULL "
        "OR (rectified_invoice_id IS NOT NULL AND corrected_quantity >= 0)",
    )


def downgrade() -> None:
    op.execute(_DOWNGRADE_GUARD)
    op.drop_constraint(op.f(_CHECK), "invoice_lines", type_="check")
    op.drop_column("invoice_lines", "corrected_quantity")
