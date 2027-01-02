"""Datos anteriores del propio profesional, para seguir ocultándolos (S10-54, RN-11).

Revision ID: 0043_anteriores_del_profesional
Revises: 0042_datos_anteriores
Create Date: 2027-01-02

``former_party_data`` guarda también lo que el profesional deja de tener en «Mis datos»: nombre,
nombre comercial, NIF, domicilio, teléfono, email e IBAN.

- ``professional_id`` es la tercera clase de dueño. ``professional`` tiene una fila por cuenta y su
  clave es ``tenant_id``, así que los dos valen lo mismo (``CHECK``). Se va con ella en cascada:
  ``delete_account_data`` (0038) no cambia.
- El teléfono, el email y el IBAN solo los tiene el profesional. Un email llega a 254 caracteres.
- Los permisos y la política de la 0042 son de la tabla entera y no cambian.
- Lo que se cambió antes de esta migración no se rellena. Las facturas emitidas y los presupuestos
  enviados llevan copia de parte, pero aún no hay cuentas con datos reales.

La vuelta atrás borra los del profesional: Claude podría volver a verlos.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043_anteriores_del_profesional"
down_revision: str | Sequence[str] | None = "0042_datos_anteriores"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "former_party_data"
_PARTY_KINDS = "kind IN ('name', 'tax_id', 'address')"


def _replace_check(name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{_TABLE}_{name}"), _TABLE, type_="check")
    op.create_check_constraint(op.f(f"ck_{_TABLE}_{name}"), _TABLE, condition)


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("professional_id", sa.Uuid(), nullable=True))
    op.alter_column(_TABLE, "value", type_=sa.String(length=254), existing_nullable=False)
    op.create_foreign_key(
        f"fk_{_TABLE}_professional",
        _TABLE,
        "professional",
        ["professional_id"],
        ["tenant_id"],
        ondelete="CASCADE",
    )
    _replace_check("owner", "num_nonnulls(customer_id, supplier_id, professional_id) = 1")
    op.create_check_constraint(
        op.f(f"ck_{_TABLE}_professional"), _TABLE, "professional_id = tenant_id"
    )
    _replace_check(
        "kind",
        f"{_PARTY_KINDS} OR (professional_id IS NOT NULL AND kind IN ('phone', 'email', 'iban'))",
    )
    op.create_index(
        f"uq_{_TABLE}_professional",
        _TABLE,
        ["tenant_id", "professional_id", "kind", "value"],
        unique=True,
        postgresql_where=sa.text("professional_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("DELETE FROM public.former_party_data WHERE professional_id IS NOT NULL")
    op.drop_index(f"uq_{_TABLE}_professional", table_name=_TABLE)
    _replace_check("kind", _PARTY_KINDS)
    op.drop_constraint(op.f(f"ck_{_TABLE}_professional"), _TABLE, type_="check")
    _replace_check("owner", "num_nonnulls(customer_id, supplier_id) = 1")
    op.drop_constraint(f"fk_{_TABLE}_professional", _TABLE, type_="foreignkey")
    op.alter_column(_TABLE, "value", type_=sa.String(length=250), existing_nullable=False)
    op.drop_column(_TABLE, "professional_id")
