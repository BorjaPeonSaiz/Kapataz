"""Editar, fusionar y borrar proveedores (Bloque 10, fase 7a; RF-CM-02, S9b-21).

Revision ID: 0041_gestion_de_proveedores
Revises: 0040_aviso_al_superadministrador
Create Date: 2027-01-02

Hasta aquí un proveedor solo se creaba, al confirmar una compra.

- ``suppliers.lock_version``: bloqueo optimista, como el de ``customers`` (0021).
- ``kapataz_app`` gana ``UPDATE`` de las columnas de la ficha, no de ``id``, ``tenant_id`` ni
  ``created_at``, y ``DELETE``. Un proveedor con compras no se borra: lo impide la clave foránea
  ``fk_purchase_documents_supplier``. Mover sus compras a otro ya lo permitía la 0028.

La vuelta atrás quita los permisos y la columna: no se pierde ningún dato del proveedor.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041_gestion_de_proveedores"
down_revision: str | Sequence[str] | None = "0040_aviso_al_superadministrador"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_EDITABLE = "name, tax_id, tax_id_type, tax_id_country, address, lock_version"
_CHECK = "ck_suppliers_lock_version"


def upgrade() -> None:
    op.add_column(
        "suppliers",
        sa.Column("lock_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(op.f(_CHECK), "suppliers", "lock_version >= 0")
    op.execute(f"GRANT UPDATE ({_EDITABLE}), DELETE ON public.suppliers TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE ({_EDITABLE}), DELETE ON public.suppliers FROM {APP_ROLE}")
    op.drop_constraint(op.f(_CHECK), "suppliers", type_="check")
    op.drop_column("suppliers", "lock_version")
