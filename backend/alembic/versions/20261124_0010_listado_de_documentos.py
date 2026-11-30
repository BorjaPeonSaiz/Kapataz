"""Índice del listado de documentos de la ingesta (RF-IN-01, RF-IN-06).

Revision ID: 0010_listado_de_documentos
Revises: 0009_contacto_del_profesional
Create Date: 2026-11-24

El listado de la pantalla de importación pide los documentos de la cuenta del
más reciente al más antiguo, por páginas con cursor (``uploaded_at``, ``id``).
Con el índice ``(tenant_id, uploaded_at, id)`` PostgreSQL lo recorre hacia
atrás desde el cursor y se para al llenar la página: ni ordena ni lee los
documentos de otras cuentas. El filtro por estado se aplica sobre ese mismo
recorrido. ``source_documents`` crece con cada PDF subido, así que la consulta
no puede depender de recorrer la tabla.

Sin cambios de permisos ni de RLS. La vuelta atrás solo borra el índice.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_listado_de_documentos"
down_revision: str | Sequence[str] | None = "0009_contacto_del_profesional"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_source_documents_tenant_id_uploaded_at"


def upgrade() -> None:
    op.create_index(_INDEX, "source_documents", ["tenant_id", "uploaded_at", "id"])


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="source_documents")
