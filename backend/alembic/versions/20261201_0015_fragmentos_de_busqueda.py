"""Fragmentos y vectores de la búsqueda híbrida (ADR-007, ajustes del 01/12/2026).

Revision ID: 0015_fragmentos_de_busqueda
Revises: 0014_asunto_del_historico
Create Date: 2026-12-01

Fase 2.1 del Bloque 5. Decisiones 5, 6 y 7 de la fase 1, aprobadas por Borja
el 01/12/2026; ``docs/02-arquitectura.md`` §5.3.

- **``kapataz_es``:** configuración de búsqueda de texto copiada de
  ``spanish``, con las palabras pasadas por ``unaccent`` antes de
  ``spanish_stem``. «baño» y «bano» dan el mismo lexema. Es un diccionario
  dentro de la configuración, no una llamada a la función ``unaccent``:
  ``to_tsvector(regconfig, text)`` sigue siendo ``IMMUTABLE`` y sirve en una
  columna generada sin marcar nada como inmutable a mano.
- **``chunks``:** un fragmento de un documento aprobado del **histórico**
  (``historical_invoices`` o ``historical_quotes``, nunca los dos), no de
  ``source_documents``: lo que se indexa es lo aprobado (RN-08), y el
  histórico solo existe mientras el documento está aprobado. Un fragmento es
  el documento entero (``document``) o una de sus líneas (``line``, con su
  posición). Lleva los metadatos para filtrar en SQL: cliente, fecha, clase
  del documento e importe en céntimos ``INTEGER`` (ADR-009). El ``tsvector``
  es una columna generada con su índice GIN. Ninguna columna guarda un NIF.
- **``chunk_embeddings``:** el vector de un fragmento con un modelo. Tipo
  ``vector`` **sin dimensión fija** y el modelo en cada fila, con PK
  ``(chunk_id, model)``: cambiar de modelo es reindexar, no migrar. La tabla
  admite vectores de dos modelos a la vez, pero el reindexado no lo usa:
  sustituye los fragmentos y borra en cascada los vectores de todos los
  modelos (ADR-007, «Implementación, fase 2», punto 5). **Sin índice HNSW ni
  IVFFlat**: la búsqueda es exacta (decisión 6) y, sin dimensión fija, no se
  podrían crear.

Claves foráneas (ADR-024: compuestas ``(tenant_id, …)``):

- ``chunks`` → histórico por ``(tenant_id, id, customer_id)``, con ``ON DELETE
  CASCADE`` y ``ON UPDATE CASCADE``. El borrado arrastra los fragmentos en la
  misma transacción que la exclusión (RN-08: ``ExcludeDocument`` borra el
  histórico) y que el borrado del documento (el histórico ya cae en cascada
  desde ``source_documents``). La actualización mantiene el cliente copiado
  en el fragmento cuando una fusión de clientes reasigna el histórico
  (RF-IN-08), la única columna del histórico que cambia; sin ella, el filtro
  por cliente se quedaría con el cliente fusionado. Por eso el histórico gana
  un ``UNIQUE (tenant_id, id, customer_id)``. La acción en cascada la ejecuta
  PostgreSQL como propietario de ``chunks``: la app no necesita ``UPDATE``.
- ``chunk_embeddings`` → ``chunks`` por ``(tenant_id, chunk_id)``, con ``ON
  DELETE CASCADE``.

La fecha y el importe copiados no necesitan cascada: el histórico no cambia
(RF-IN-09, trigger ``KZF08`` de la 0005).

Aislamiento: ``tenant_id`` y la política ``tenant_isolation`` en las dos
tablas, sin ``FORCE`` como todas las de negocio desde la 0003 (el propietario
no queda filtrado). Permisos de ``kapataz_app``: ``SELECT``, ``INSERT`` y
``DELETE``; reindexar es borrar e insertar, y nada se actualiza en sitio.

pgvector no es una extensión de confianza (su ``vector.control`` no lleva
``trusted``), a diferencia de ``unaccent`` y ``pg_trgm`` en la 0005: solo la
crea un superusuario. La crean ``10-roles.sh`` en producción y en el CI, y
``tests/integration/conftest.py`` en la base de pruebas local. Aquí ``CREATE
EXTENSION IF NOT EXISTS`` solo comprueba que existe: si falta, la migración
falla al empezar, con «permission denied», y no crea nada. Por lo mismo, la
vuelta atrás no la borra: no es de esta migración.

Ninguna función nueva, así que ningún ``search_path`` que fijar (0013).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects import postgresql

revision: str = "0015_fragmentos_de_busqueda"
down_revision: str | Sequence[str] | None = "0014_asunto_del_historico"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
_GRANTS: dict[str, str] = {
    "chunks": "SELECT, INSERT, DELETE",
    "chunk_embeddings": "SELECT, INSERT, DELETE",
}
_HISTORICAL = (
    ("historical_invoices", "historical_invoice_id", "invoice"),
    ("historical_quotes", "historical_quote_id", "quote"),
)

TEXT_SEARCH_CONFIG = "public.kapataz_es"
# Todas las clases de palabra que ``spanish`` pasa por ``spanish_stem``.
# ``unaccent`` es un diccionario de filtro: devuelve la palabra sin tildes ni
# diéresis (y la ñ como n) y la pasa al siguiente, que la reduce a su raíz.
_WORD_TOKENS = "asciihword, asciiword, hword, hword_asciipart, hword_part, word"

# Tope del texto de un fragmento: holgado para el documento entero (asunto,
# cliente y líneas resumidas); el troceado decide cuánto cabe en el modelo.
MAX_CHUNK_CONTENT = 8000
# Nombre del modelo tal como lo fija su fichero (``organización/modelo``).
_MODEL_FORMAT = "'^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$'"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    op.execute(f"CREATE TEXT SEARCH CONFIGURATION {TEXT_SEARCH_CONFIG} (COPY = pg_catalog.spanish)")
    op.execute(
        f"ALTER TEXT SEARCH CONFIGURATION {TEXT_SEARCH_CONFIG} ALTER MAPPING FOR {_WORD_TOKENS} "
        "WITH public.unaccent, pg_catalog.spanish_stem"
    )
    for table, _, _ in _HISTORICAL:
        op.create_unique_constraint(
            f"uq_{table}_tenant_id_id_customer_id", table, ["tenant_id", "id", "customer_id"]
        )
    _create_chunks()
    _create_chunk_embeddings()
    for table, privileges in _GRANTS.items():
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON public.{table} "
            f"USING (tenant_id = {_CURRENT_TENANT}) "
            f"WITH CHECK (tenant_id = {_CURRENT_TENANT})"
        )
        op.execute(f"GRANT {privileges} ON public.{table} TO {APP_ROLE}")


def _create_chunks() -> None:
    op.create_table(
        "chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("historical_invoice_id", sa.Uuid(), nullable=True),
        sa.Column("historical_quote_id", sa.Uuid(), nullable=True),
        sa.Column("document_kind", sa.String(length=16), nullable=False),
        sa.Column("chunk_kind", sa.String(length=16), nullable=False),
        sa.Column("line_position", sa.Integer(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed(f"to_tsvector('{TEXT_SEARCH_CONFIG}'::regconfig, content)", persisted=True),
            nullable=False,
        ),
        sa.CheckConstraint(
            "num_nonnulls(historical_invoice_id, historical_quote_id) = 1",
            name=op.f("ck_chunks_one_document"),
        ),
        sa.CheckConstraint(
            "document_kind IN ('factura', 'presupuesto') "
            "AND (document_kind = 'factura') = (historical_invoice_id IS NOT NULL)",
            name=op.f("ck_chunks_document_kind"),
        ),
        sa.CheckConstraint("chunk_kind IN ('document', 'line')", name=op.f("ck_chunks_chunk_kind")),
        sa.CheckConstraint(
            "(chunk_kind = 'line') = (line_position IS NOT NULL) "
            "AND (line_position IS NULL OR line_position >= 0)",
            name=op.f("ck_chunks_line_position"),
        ),
        sa.CheckConstraint(
            f"char_length(content) <= {MAX_CHUNK_CONTENT} AND content ~ '[^[:space:]]'",
            name=op.f("ck_chunks_content"),
        ),
        *(
            sa.ForeignKeyConstraint(
                ["tenant_id", column, "customer_id"],
                [f"{table}.tenant_id", f"{table}.id", f"{table}.customer_id"],
                name=f"fk_chunks_historical_{suffix}",
                ondelete="CASCADE",
                onupdate="CASCADE",
            )
            for table, column, suffix in _HISTORICAL
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_chunks_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunks")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_chunks_tenant_id_id"),
        # Un fragmento del documento y uno por línea: reindexar no duplica.
        sa.UniqueConstraint(
            "tenant_id",
            "historical_invoice_id",
            "historical_quote_id",
            "line_position",
            name="uq_chunks_position",
            postgresql_nulls_not_distinct=True,
        ),
    )
    # La restricción única empieza por la factura: el presupuesto necesita su
    # índice para el borrado y la actualización en cascada.
    op.create_index(
        "ix_chunks_tenant_id_historical_quote_id",
        "chunks",
        ["tenant_id", "historical_quote_id"],
    )
    op.create_index("ix_chunks_search_vector", "chunks", ["search_vector"], postgresql_using="gin")


def _create_chunk_embeddings() -> None:
    op.create_table(
        "chunk_embeddings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("embedding", VECTOR(), nullable=False),
        sa.CheckConstraint(f"model ~ {_MODEL_FORMAT}", name=op.f("ck_chunk_embeddings_model")),
        # Un vector nulo no tiene dirección: la distancia coseno daría NaN.
        sa.CheckConstraint(
            "public.vector_norm(embedding) > 0", name=op.f("ck_chunk_embeddings_not_zero")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "chunk_id"],
            ["chunks.tenant_id", "chunks.id"],
            name="fk_chunk_embeddings_chunk",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_chunk_embeddings_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("chunk_id", "model", name=op.f("pk_chunk_embeddings")),
    )
    # La búsqueda exacta recorre los vectores de una cuenta con el modelo en uso.
    op.create_index(
        "ix_chunk_embeddings_tenant_id_model", "chunk_embeddings", ["tenant_id", "model"]
    )


def downgrade() -> None:
    # Las políticas se van con sus tablas.
    for table in _GRANTS:
        op.execute(f"REVOKE ALL ON public.{table} FROM {APP_ROLE}")
    op.drop_index("ix_chunk_embeddings_tenant_id_model", table_name="chunk_embeddings")
    op.drop_table("chunk_embeddings")
    op.drop_index("ix_chunks_search_vector", table_name="chunks")
    op.drop_index("ix_chunks_tenant_id_historical_quote_id", table_name="chunks")
    op.drop_table("chunks")
    for table, _, _ in reversed(_HISTORICAL):
        op.drop_constraint(f"uq_{table}_tenant_id_id_customer_id", table, type_="unique")
    op.execute(f"DROP TEXT SEARCH CONFIGURATION {TEXT_SEARCH_CONFIG}")
