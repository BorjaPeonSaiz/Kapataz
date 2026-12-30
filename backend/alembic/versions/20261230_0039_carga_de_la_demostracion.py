"""Carga de la demostración desde la app (Bloque 10, fase 9).

Revision ID: 0039_carga_de_la_demostracion
Revises: 0038_borrado_de_una_cuenta
Create Date: 2026-12-30

RF-CF-04. ``tenants.demo_loading_since`` dice desde cuándo se cargan los datos de ejemplo de un
espacio de demostración, y vale NULL cuando ya están enteros. La carga son varias transacciones,
porque la base de datos solo admite una emisión en cada una: sin la marca, si el servidor se para a
medias, el usuario entraría en una demostración sin parte de sus facturas. Los espacios que ya
existen están enteros.

La app puede escribirla, como el nombre, solo en la fila de la cuenta fijada (RLS).

No se deshace con una carga a medias: la versión anterior la daría por entera.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039_carga_de_la_demostracion"
down_revision: str | Sequence[str] | None = "0038_borrado_de_una_cuenta"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"


def upgrade() -> None:
    op.add_column(
        "tenants", sa.Column("demo_loading_since", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_tenants_demo_loading"), "tenants", "demo_loading_since IS NULL OR kind = 'demo'"
    )
    op.execute(f"GRANT UPDATE (demo_loading_since) ON public.tenants TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(
        """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.tenants WHERE demo_loading_since IS NOT NULL) THEN
        RAISE EXCEPTION 'RF-CF-04: hay una demostración a medio cargar; vacíala antes de '
            'deshacer la 0039.';
    END IF;
END
$$"""
    )
    # Quitar la columna quita también su permiso y su CHECK.
    op.drop_column("tenants", "demo_loading_since")
