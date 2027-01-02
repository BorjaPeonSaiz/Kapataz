"""Datos anteriores de clientes y proveedores, para seguir ocultándolos (S10-54, RN-11).

Revision ID: 0042_datos_anteriores
Revises: 0041_gestion_de_proveedores
Create Date: 2027-01-02

``former_party_data`` guarda el nombre, el NIF y el domicilio que dejan de estar en una ficha al
corregirla o fusionarla. Se suman al diccionario de seudónimos (ADR-030) y no tienen otro uso.

- Cada fila es un dato de un cliente o de un proveedor, nunca de los dos, y se va con él en
  cascada. Por eso ``delete_account_data`` (0038) no cambia: borra antes sus fichas.
- ``kapataz_app`` los crea, los lee y los borra, pero no los modifica. ``DELETE`` es para quitar
  uno suelto si alguien pide suprimirlo (``kapataz-admin forget-former-data``).
- Lo que se corrigió antes de esta migración no se puede recuperar.

La vuelta atrás borra la tabla: esos datos se pierden y Claude podría volver a verlos.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042_datos_anteriores"
down_revision: str | Sequence[str] | None = "0041_gestion_de_proveedores"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_TABLE = "former_party_data"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
_OWNERS = {"customer": "customers", "supplier": "suppliers"}


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("supplier_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("value", sa.String(length=250), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "num_nonnulls(customer_id, supplier_id) = 1", name=op.f("ck_former_party_data_owner")
        ),
        sa.CheckConstraint(
            "kind IN ('name', 'tax_id', 'address')", name=op.f("ck_former_party_data_kind")
        ),
        sa.CheckConstraint(
            "value = btrim(value) AND value <> ''", name=op.f("ck_former_party_data_value")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_former_party_data_tenant_id_tenants")
        ),
        *(
            sa.ForeignKeyConstraint(
                ["tenant_id", f"{owner}_id"],
                [f"{parent}.tenant_id", f"{parent}.id"],
                name=f"fk_former_party_data_{owner}",
                ondelete="CASCADE",
            )
            for owner, parent in _OWNERS.items()
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_former_party_data")),
    )
    # Un dato, una vez por dueño. Sirven también para leer los de una cuenta y para la cascada.
    for owner in _OWNERS:
        op.create_index(
            f"uq_former_party_data_{owner}",
            _TABLE,
            ["tenant_id", f"{owner}_id", "kind", "value"],
            unique=True,
            postgresql_where=sa.column(f"{owner}_id").is_not(None),
        )
    op.execute(f"ALTER TABLE public.{_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON public.{_TABLE} "
        f"USING (tenant_id = {_CURRENT_TENANT}) WITH CHECK (tenant_id = {_CURRENT_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT, DELETE ON public.{_TABLE} TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table(_TABLE)
