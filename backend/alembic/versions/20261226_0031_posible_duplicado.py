"""Posible duplicado y listado de compras (Bloque 9b, fase 4; RF-IN-05, RF-CM-01).

``source_documents.duplicate_key`` es el sha256 de emisor, número y fecha
(``domain/documents/duplicates.py``), con su índice por cuenta, y
``duplicate_of``, el otro documento que los tiene iguales. Los documentos que
ya había reciben su clave aquí, con la misma regla en SQL, para que uno nuevo
se compare con ellos; no se marca ninguno de los que ya estaban, que se
comprueban al abrirlos y al aprobarlos.

Los dos índices de ``purchase_documents`` pasan a llevar la fecha y el id, que
es el orden del listado: cada página se lee del índice, sin ordenar.

La vuelta atrás solo pierde lo que se puede volver a calcular.

Revision ID: 0031_posible_duplicado
Revises: 0030_compras_confirmadas
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031_posible_duplicado"
down_revision: str | Sequence[str] | None = "0030_compras_confirmadas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Un NIF-IVA español va sin su «ES», como ``domestic_tax_id``. Aquí no se
# comprueba el control: con uno mal impreso, como mucho, no se avisa.
_FILL = r"""
UPDATE public.source_documents d SET duplicate_key = encode(sha256(convert_to(
        f.who || '|' || f.number || '|' || f.issued, 'UTF8')), 'hex')
  FROM (
    SELECT x.tenant_id, x.extraction_id,
           COALESCE(
               regexp_replace(max(x.value) FILTER (WHERE x.path = 'issuer.tax_id'),
                              '^ES(?=[0-9A-Z]{9}$)', ''),
               lower(regexp_replace(max(x.value) FILTER (WHERE x.path = 'issuer.name'),
                                    '\s', '', 'g'))) AS who,
           lower(regexp_replace(max(x.value) FILTER (WHERE x.path = 'number'),
                                '\s', '', 'g')) AS number,
           max(x.value) FILTER (WHERE x.path = 'issue_date') AS issued
      FROM public.extraction_fields x
     WHERE x.path IN ('issuer.tax_id', 'issuer.name', 'number', 'issue_date')
     GROUP BY x.tenant_id, x.extraction_id
  ) f
 WHERE f.tenant_id = d.tenant_id AND f.extraction_id = d.current_extraction_id
   AND f.who <> '' AND f.number <> '' AND f.issued IS NOT NULL
"""


# Las columnas que tenía cada índice y las que se le añaden.
_LISTING_INDEXES = {
    "ix_purchase_documents_tenant_id_supplier_id": (
        ["tenant_id", "supplier_id"],
        ["issue_date", "id"],
    ),
    "ix_purchase_documents_tenant_id_issue_date": (["tenant_id", "issue_date"], ["id"]),
}


def upgrade() -> None:
    op.add_column("source_documents", sa.Column("duplicate_key", sa.CHAR(length=64), nullable=True))
    op.add_column("source_documents", sa.Column("duplicate_of", sa.Uuid(), nullable=True))
    op.create_index(
        "ix_source_documents_tenant_id_duplicate_key",
        "source_documents",
        ["tenant_id", "duplicate_key"],
        postgresql_where=sa.text("duplicate_key IS NOT NULL"),
    )
    # Para la clave foránea: al borrar un documento busca los que apuntan a él.
    op.create_index(
        "ix_source_documents_tenant_id_duplicate_of",
        "source_documents",
        ["tenant_id", "duplicate_of"],
        postgresql_where=sa.text("duplicate_of IS NOT NULL"),
    )
    op.create_foreign_key(
        "fk_source_documents_duplicate_of",
        "source_documents",
        "source_documents",
        ["tenant_id", "duplicate_of"],
        ["tenant_id", "id"],
        ondelete="SET NULL (duplicate_of)",
    )
    op.execute(_FILL)
    for name, (columns, added) in _LISTING_INDEXES.items():
        op.drop_index(name, table_name="purchase_documents")
        op.create_index(name, "purchase_documents", [*columns, *added])


def downgrade() -> None:
    for name, (columns, _) in _LISTING_INDEXES.items():
        op.drop_index(name, table_name="purchase_documents")
        op.create_index(name, "purchase_documents", columns)
    op.drop_constraint("fk_source_documents_duplicate_of", "source_documents", type_="foreignkey")
    op.drop_index("ix_source_documents_tenant_id_duplicate_of", table_name="source_documents")
    op.drop_index("ix_source_documents_tenant_id_duplicate_key", table_name="source_documents")
    op.drop_column("source_documents", "duplicate_of")
    op.drop_column("source_documents", "duplicate_key")
