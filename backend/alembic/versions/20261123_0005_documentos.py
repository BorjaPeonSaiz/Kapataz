"""Ingesta de documentos e histórico importado (RF-IN-01 a RF-IN-09, RN-08, ADR-017).

Revision ID: 0005_documentos
Revises: 0004_espacio_de_demostracion
Create Date: 2026-11-23

Tablas (ADR-017, «Qué necesita la migración de la fase 2»):

- ``source_documents``: un PDF importado y su estado en la ingesta. El hash de
  contenido es único por cuenta (RF-IN-07): la misma huella en dos cuentas no
  choca. Los ``CHECK`` repiten los invariantes de ``SourceDocument``.
- ``extractions`` y ``extraction_fields``: la extracción del modelo y cada
  corrección son filas nuevas (RF-IN-06); un campo por ruta, con su valor en
  texto canónico, su confianza y, si la tiene, su posición en el PDF.
- ``historical_invoices`` y ``historical_quotes`` (propuesta A de ADR-017):
  lo impreso, sin serie, sin contador y sin enlace con ``billing_records``.
- ``historical_vat_rows`` y ``historical_lines``: el desglose de IVA y las
  líneas de una factura o de un presupuesto del histórico, con dos claves
  foráneas excluyentes.

Aislamiento (ADR-024), como en la 0003: ``tenant_id`` y la política
``tenant_isolation`` en cada tabla; claves foráneas compuestas ``(tenant_id,
…)``. Importes en céntimos ``INTEGER`` y porcentajes en ``numeric(5,2)``
(ADR-009).

Triggers (``KZF08``, por RN-F-08; actúan también para el propietario):

- **Histórico de solo lectura** (RF-IN-09): un ``UPDATE`` de
  ``historical_invoices`` o ``historical_quotes`` falla salvo que solo cambie
  ``customer_id`` (fusión de clientes confirmada, RF-IN-08). Un ``UPDATE`` de
  sus líneas o de sus filas de IVA falla siempre.
- **Histórico completo y cerrado:** la cabecera guarda cuántas líneas y filas
  de IVA tiene, y al confirmar la transacción cada una de ellas cuadra con lo
  insertado. Así no se puede añadir una línea más tarde, que también sería
  modificarlo. Una línea o una fila solo se borra con su cabecera (en cascada).
- **Alta atada:** un ``INSERT`` en el histórico exige que su documento esté
  ``approved`` y sea de la clase de la tabla (``factura`` o ``presupuesto``).
  La cuenta la asegura la clave foránea compuesta.
- **Aprobado si y solo si tiene histórico** (RN-08), al confirmar: un
  documento ``approved`` tiene su histórico, y uno que deja de estarlo
  (exclusión) lo pierde en la misma transacción.
- **Extracciones de solo inserción:** ni ``extractions`` ni
  ``extraction_fields`` admiten ``UPDATE``; la extracción guarda cuántos campos
  tiene, como el histórico sus líneas, y una extracción o un campo solo se
  borran con su documento.
- ``TRUNCATE`` rechazado con ``KZF00`` en las siete tablas, como en el núcleo
  fiscal, con la función de la 0003.

El ``DELETE`` del histórico queda permitido: es la exclusión de RN-08.

Progreso para el SSE (fase 4): cada alta o cambio de estado de un documento
avisa por ``NOTIFY kapataz_documentos`` al confirmar la transacción, con la
cuenta, el documento y el estado (ni el nombre del fichero ni nada del
contenido). El endpoint escucha el canal y relee con RLS los documentos de la
cuenta de la sesión.

Clientes (RF-IN-08): ``pg_trgm`` y ``unaccent`` (extensiones de confianza de la
distribución de PostgreSQL, que puede crear el propietario de la base de datos)
y un índice GIN de trigramas sobre el nombre sin acentos ni mayúsculas, para
proponer fusiones por similitud.

Permisos mínimos de ``kapataz_app``: ``source_documents`` sin ``DELETE`` (aún
no hay caso de uso que borre); extracciones, campos, líneas y filas de IVA
solo ``SELECT`` e ``INSERT``; el histórico, ``SELECT``, ``INSERT``, ``DELETE``
y ``UPDATE`` de la columna ``customer_id`` (basta también para ``SELECT … FOR
UPDATE``).

``search_path`` fijo y tablas con su esquema en toda función (S2-01).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_documentos"
down_revision: str | Sequence[str] | None = "0004_espacio_de_demostracion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
_ERRCODE = "KZF08"
NOTIFY_CHANNEL = "kapataz_documentos"

_GRANTS: dict[str, str] = {
    "source_documents": "SELECT, INSERT, UPDATE",
    "extractions": "SELECT, INSERT",
    "extraction_fields": "SELECT, INSERT",
    "historical_invoices": "SELECT, INSERT, DELETE",
    "historical_quotes": "SELECT, INSERT, DELETE",
    "historical_vat_rows": "SELECT, INSERT",
    "historical_lines": "SELECT, INSERT",
}
_HISTORICAL_HEADERS = ("historical_invoices", "historical_quotes")
_HISTORICAL_CHILDREN = ("historical_vat_rows", "historical_lines")

_HEADER = "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS"

_STATUSES = (
    "'uploaded', 'read', 'needs_review', 'ready', 'approved', 'discarded', 'excluded', 'failed'"
)
_WITH_EXTRACTION = "'needs_review', 'ready', 'approved', 'excluded'"
_WITH_TEXT = f"'read', 'discarded', {_WITH_EXTRACTION}"
_DISCARDED_AS = (
    "'albaran_proveedor', 'factura_proveedor', 'carta_comunidad', 'hoja_de_pedido', "
    "'parte_de_trabajo', 'desconocido'"
)
_FAILURES = (
    "'encrypted', 'unreadable', 'too_large', 'pseudonymization_failed', 'ai_unavailable', "
    "'ai_limit_reached', 'invalid_extraction', 'internal'"
)
_PRINTED_TAX_ID = "'^[A-Z0-9]{1,20}$'"
_PERCENT = "BETWEEN 0 AND 100"

# RF-IN-09. El histórico es lo impreso y no cambia; solo se reasigna el cliente
# al confirmar una fusión (RF-IN-08). Corregir es excluir y volver a aprobar.
_HISTORICAL_READ_ONLY = f"""
CREATE FUNCTION public.historical_read_only() {_HEADER} $$
BEGIN
    IF to_jsonb(NEW) - 'customer_id' IS DISTINCT FROM to_jsonb(OLD) - 'customer_id' THEN
        RAISE EXCEPTION 'RN-F-08: el histórico importado no se modifica; solo cambia su cliente.'
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN NEW;
END;
$$
"""

# Una línea, una fila de IVA, una extracción o un campo no cambian nunca.
_REJECT_UPDATE = f"""
CREATE FUNCTION public.document_row_immutable() {_HEADER} $$
BEGIN
    RAISE EXCEPTION 'RN-F-08: % no se modifica; se guarda otra versión.', TG_TABLE_NAME
        USING ERRCODE = '{_ERRCODE}';
END;
$$
"""

# Una fila dependiente solo se borra con su cabecera (en cascada): borrar una
# sola línea de un histórico o un campo de una extracción sería modificarlos.
# TG_ARGV[0] es la tabla de la cabecera y TG_ARGV[1] la columna que la cita.
# En la cascada, la cabecera ya no está cuando se borran sus filas.
_DELETE_ONLY_WITH_PARENT = f"""
CREATE FUNCTION public.document_row_deleted_with_parent() {_HEADER} $$
DECLARE
    parent_id uuid := (to_jsonb(OLD) ->> TG_ARGV[1])::uuid;
    parent_exists boolean;
BEGIN
    IF parent_id IS NULL THEN
        RETURN OLD;
    END IF;
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.%I p WHERE p.tenant_id = $1 '
                   'AND p.id = $2)', TG_ARGV[0])
        INTO parent_exists USING OLD.tenant_id, parent_id;
    IF parent_exists THEN
        RAISE EXCEPTION 'RN-F-08: % solo se borra junto con su %.', TG_TABLE_NAME, TG_ARGV[0]
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN OLD;
END;
$$
"""

# Al confirmar: la cabecera tiene exactamente las filas que dice tener. Una
# línea añadida después a un histórico (o un campo a una extracción) descuadra
# la cuenta. TG_ARGV: tabla de la cabecera, columna que la cita y columna de la
# cabecera con el número de filas. Si la cabecera ya no está, no hay nada que
# comprobar: se borró en la misma transacción.
_CHILDREN_COMPLETE = f"""
CREATE FUNCTION public.document_rows_complete() {_HEADER} $$
DECLARE
    parent_id uuid := (to_jsonb(NEW) ->> TG_ARGV[1])::uuid;
    expected integer;
    actual integer;
BEGIN
    IF parent_id IS NULL THEN
        RETURN NULL;
    END IF;
    EXECUTE format('SELECT p.%I FROM public.%I p WHERE p.tenant_id = $1 AND p.id = $2',
                   TG_ARGV[2], TG_ARGV[0])
        INTO expected USING NEW.tenant_id, parent_id;
    IF expected IS NULL THEN
        RETURN NULL;
    END IF;
    EXECUTE format('SELECT count(*) FROM public.%I c WHERE c.tenant_id = $1 AND c.%I = $2',
                   TG_TABLE_NAME, TG_ARGV[1])
        INTO actual USING NEW.tenant_id, parent_id;
    IF actual <> expected THEN
        RAISE EXCEPTION 'RN-F-08: % no cuadra con su %: % filas de %.',
            TG_TABLE_NAME, TG_ARGV[0], actual, expected
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN NULL;
END;
$$
"""

# Lo mismo desde la cabecera, al confirmar la transacción que la crea: una
# cabecera sin sus filas (o con menos) tampoco cuadra. TG_ARGV va de tres en
# tres: tabla de las filas, columna que cita la cabecera y columna de la
# cabecera con el número de filas.
_HEADER_COMPLETE = f"""
CREATE FUNCTION public.document_header_complete() {_HEADER} $$
DECLARE
    i integer := 0;
    expected integer;
    actual integer;
BEGIN
    WHILE i < TG_NARGS LOOP
        EXECUTE format('SELECT h.%I FROM public.%I h WHERE h.tenant_id = $1 AND h.id = $2',
                       TG_ARGV[i + 2], TG_TABLE_NAME)
            INTO expected USING NEW.tenant_id, NEW.id;
        IF expected IS NULL THEN
            RETURN NULL;
        END IF;
        EXECUTE format('SELECT count(*) FROM public.%I c WHERE c.tenant_id = $1 AND c.%I = $2',
                       TG_ARGV[i], TG_ARGV[i + 1])
            INTO actual USING NEW.tenant_id, NEW.id;
        IF actual <> expected THEN
            RAISE EXCEPTION 'RN-F-08: % no cuadra con su %: % filas de %.',
                TG_ARGV[i], TG_TABLE_NAME, actual, expected
                USING ERRCODE = '{_ERRCODE}';
        END IF;
        i := i + 3;
    END LOOP;
    RETURN NULL;
END;
$$
"""

# ADR-017: el histórico solo nace de un documento aprobado y de su clase.
# TG_ARGV[0] es la clase de la tabla. AFTER: RLS y la clave foránea compuesta
# ya han comprobado que el documento es de la cuenta.
_HISTORICAL_INSERT_BOUND = f"""
CREATE FUNCTION public.historical_insert_bound() {_HEADER} $$
DECLARE
    document public.source_documents%ROWTYPE;
BEGIN
    SELECT * INTO document FROM public.source_documents d
        WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.source_document_id;
    IF NOT FOUND OR document.status IS DISTINCT FROM 'approved' THEN
        RAISE EXCEPTION 'RN-F-08: el histórico solo nace de un documento aprobado.'
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    IF document.kind IS DISTINCT FROM TG_ARGV[0] THEN
        RAISE EXCEPTION 'RN-F-08: el documento no es de la clase de %.', TG_TABLE_NAME
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN NULL;
END;
$$
"""

# RN-08, al confirmar: un documento aprobado tiene su histórico (de su clase) y
# uno que no lo está no tiene ninguno. Se relee el documento: lo que cuenta es
# cómo queda al final de la transacción. Lo disparan el documento (al cambiar
# de estado) y el histórico (al borrarse).
_APPROVED_HAS_HISTORICAL = f"""
CREATE FUNCTION public.source_document_historical_consistent() {_HEADER} $$
DECLARE
    document_id uuid;
    document public.source_documents%ROWTYPE;
    invoices integer;
    quotes integer;
BEGIN
    IF TG_TABLE_NAME = 'source_documents' THEN
        document_id := NEW.id;
    ELSE
        document_id := OLD.source_document_id;
    END IF;
    SELECT * INTO document FROM public.source_documents d WHERE d.id = document_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT count(*) INTO invoices FROM public.historical_invoices h
        WHERE h.tenant_id = document.tenant_id AND h.source_document_id = document.id;
    SELECT count(*) INTO quotes FROM public.historical_quotes h
        WHERE h.tenant_id = document.tenant_id AND h.source_document_id = document.id;
    IF document.status = 'approved' THEN
        IF (document.kind = 'factura' AND invoices = 1 AND quotes = 0)
            OR (document.kind = 'presupuesto' AND quotes = 1 AND invoices = 0) THEN
            RETURN NULL;
        END IF;
        RAISE EXCEPTION 'RN-08: un documento aprobado tiene su histórico.'
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    IF invoices + quotes > 0 THEN
        RAISE EXCEPTION 'RN-08: un documento que no está aprobado no tiene histórico.'
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN NULL;
END;
$$
"""

# Progreso de la ingesta para el SSE (fase 4). NOTIFY se entrega al confirmar
# la transacción, y nunca si se deshace. Solo identificadores y estado.
_NOTIFY_PROGRESS = f"""
CREATE FUNCTION public.source_documents_notify_progress() {_HEADER} $$
BEGIN
    PERFORM pg_notify('{NOTIFY_CHANNEL}', json_build_object(
        'tenant_id', NEW.tenant_id, 'document_id', NEW.id, 'status', NEW.status)::text);
    RETURN NULL;
END;
$$
"""

# Clave de comparación de nombres de cliente: sin acentos y en minúsculas.
# unaccent con su diccionario explícito es estable, así que la función puede
# ser IMMUTABLE y servir para el índice. Recibe varchar, el tipo de
# customers.name: así el índice no lleva conversión y Alembic lo compara.
_CUSTOMER_NAME_KEY = """
CREATE FUNCTION public.customer_name_key(name character varying) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT lower(public.unaccent('public.unaccent'::regdictionary, name))
$$
"""

_FUNCTIONS = (
    "historical_read_only()",
    "document_row_immutable()",
    "document_row_deleted_with_parent()",
    "document_rows_complete()",
    "document_header_complete()",
    "historical_insert_bound()",
    "source_document_historical_consistent()",
    "source_documents_notify_progress()",
    "customer_name_key(character varying)",
)

_DEFERRED = "DEFERRABLE INITIALLY DEFERRED"


def _child_triggers(table: str, parent: str, column: str, count_column: str) -> list[str]:
    """Triggers de una fila dependiente de ``parent`` a través de ``column``."""
    suffix = parent.removesuffix("s")
    return [
        (
            f"CREATE TRIGGER {table}_{suffix}_deleted_with_parent "
            f"BEFORE DELETE ON public.{table} FOR EACH ROW "
            f"EXECUTE FUNCTION public.document_row_deleted_with_parent('{parent}', '{column}')"
        ),
        (
            f"CREATE CONSTRAINT TRIGGER {table}_{suffix}_complete "
            f"AFTER INSERT ON public.{table} {_DEFERRED} FOR EACH ROW "
            f"WHEN (NEW.{column} IS NOT NULL) "
            f"EXECUTE FUNCTION public.document_rows_complete('{parent}', '{column}', "
            f"'{count_column}')"
        ),
    ]


_TRIGGERS = (
    *(
        f"CREATE TRIGGER {table}_read_only BEFORE UPDATE ON public.{table} "
        "FOR EACH ROW EXECUTE FUNCTION public.historical_read_only()"
        for table in _HISTORICAL_HEADERS
    ),
    *(
        f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON public.{table} "
        "FOR EACH ROW EXECUTE FUNCTION public.document_row_immutable()"
        for table in (*_HISTORICAL_CHILDREN, "extractions", "extraction_fields")
    ),
    (
        "CREATE TRIGGER historical_invoices_insert_bound AFTER INSERT "
        "ON public.historical_invoices FOR EACH ROW "
        "EXECUTE FUNCTION public.historical_insert_bound('factura')"
    ),
    (
        "CREATE TRIGGER historical_quotes_insert_bound AFTER INSERT "
        "ON public.historical_quotes FOR EACH ROW "
        "EXECUTE FUNCTION public.historical_insert_bound('presupuesto')"
    ),
    *(
        trigger
        for child in _HISTORICAL_CHILDREN
        for header, column in (
            ("historical_invoices", "historical_invoice_id"),
            ("historical_quotes", "historical_quote_id"),
        )
        for trigger in _child_triggers(
            child,
            header,
            column,
            "vat_row_count" if child == "historical_vat_rows" else "line_count",
        )
    ),
    *_child_triggers("extraction_fields", "extractions", "extraction_id", "field_count"),
    *(
        f"CREATE CONSTRAINT TRIGGER {table}_complete AFTER INSERT ON public.{table} "
        f"{_DEFERRED} FOR EACH ROW EXECUTE FUNCTION public.document_header_complete("
        f"'historical_lines', '{column}', 'line_count', "
        f"'historical_vat_rows', '{column}', 'vat_row_count')"
        for table, column in (
            ("historical_invoices", "historical_invoice_id"),
            ("historical_quotes", "historical_quote_id"),
        )
    ),
    (
        f"CREATE CONSTRAINT TRIGGER extractions_complete AFTER INSERT ON public.extractions "
        f"{_DEFERRED} FOR EACH ROW EXECUTE FUNCTION public.document_header_complete("
        f"'extraction_fields', 'extraction_id', 'field_count')"
    ),
    (
        "CREATE TRIGGER extractions_source_document_deleted_with_parent "
        "BEFORE DELETE ON public.extractions FOR EACH ROW "
        "EXECUTE FUNCTION public.document_row_deleted_with_parent("
        "'source_documents', 'source_document_id')"
    ),
    (
        f"CREATE CONSTRAINT TRIGGER source_documents_historical_consistent "
        f"AFTER INSERT OR UPDATE OF status ON public.source_documents {_DEFERRED} "
        f"FOR EACH ROW EXECUTE FUNCTION public.source_document_historical_consistent()"
    ),
    *(
        f"CREATE CONSTRAINT TRIGGER {table}_document_consistent "
        f"AFTER DELETE ON public.{table} {_DEFERRED} "
        f"FOR EACH ROW EXECUTE FUNCTION public.source_document_historical_consistent()"
        for table in _HISTORICAL_HEADERS
    ),
    (
        "CREATE TRIGGER source_documents_notify_progress "
        "AFTER INSERT OR UPDATE OF status ON public.source_documents "
        "FOR EACH ROW EXECUTE FUNCTION public.source_documents_notify_progress()"
    ),
    *(
        f"CREATE TRIGGER {table}_reject_truncate BEFORE TRUNCATE ON public.{table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.reject_truncate_of_fiscal_table()"
        for table in _GRANTS
    ),
)


def upgrade() -> None:
    # Extensiones de confianza (trusted): las crea el propietario de la base de
    # datos sin ser superusuario. Vienen con la imagen de PostgreSQL.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public")
    _create_tables()
    _secure_tables()
    for function in (
        _HISTORICAL_READ_ONLY,
        _REJECT_UPDATE,
        _DELETE_ONLY_WITH_PARENT,
        _CHILDREN_COMPLETE,
        _HEADER_COMPLETE,
        _HISTORICAL_INSERT_BOUND,
        _APPROVED_HAS_HISTORICAL,
        _NOTIFY_PROGRESS,
        _CUSTOMER_NAME_KEY,
    ):
        op.execute(function)
    for trigger in _TRIGGERS:
        op.execute(trigger)
    # RF-IN-08: candidatos por similitud de nombre (operador % de pg_trgm).
    op.execute(
        "CREATE INDEX ix_customers_name_trgm ON public.customers "
        "USING gin (public.customer_name_key(name) public.gin_trgm_ops)"
    )


def _amount(name: str, *, nullable: bool = False) -> sa.Column[int]:
    return sa.Column(name, sa.Integer(), nullable=nullable)


def _percentage(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.Numeric(precision=5, scale=2), nullable=True)


def _create_tables() -> None:
    op.create_table(
        "source_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=True),
        sa.Column("text_source", sa.String(length=16), nullable=True),
        sa.Column("discarded_as", sa.String(length=32), nullable=True),
        sa.Column("failure", sa.String(length=32), nullable=True),
        sa.Column(
            "suspicious_content",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_extraction_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_source_documents_content_hash")
        ),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name=op.f("ck_source_documents_status")),
        sa.CheckConstraint(
            "kind IS NULL OR kind IN ('factura', 'presupuesto', 'otro')",
            name=op.f("ck_source_documents_kind"),
        ),
        sa.CheckConstraint(
            "text_source IS NULL OR text_source IN ('pdf_text', 'ocr')",
            name=op.f("ck_source_documents_text_source_values"),
        ),
        sa.CheckConstraint(
            f"discarded_as IS NULL OR discarded_as IN ({_DISCARDED_AS})",
            name=op.f("ck_source_documents_discarded_as_values"),
        ),
        sa.CheckConstraint(
            f"failure IS NULL OR failure IN ({_FAILURES})",
            name=op.f("ck_source_documents_failure_values"),
        ),
        sa.CheckConstraint(
            "(status = 'discarded') = (discarded_as IS NOT NULL) "
            "AND (status = 'discarded') = (kind IS NOT DISTINCT FROM 'otro')",
            name=op.f("ck_source_documents_discarded"),
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (failure IS NOT NULL)", name=op.f("ck_source_documents_failed")
        ),
        sa.CheckConstraint(
            "(status = 'approved') = (approved_at IS NOT NULL)",
            name=op.f("ck_source_documents_approved"),
        ),
        sa.CheckConstraint(
            f"(status IN ({_WITH_EXTRACTION})) = (current_extraction_id IS NOT NULL)",
            name=op.f("ck_source_documents_extraction"),
        ),
        sa.CheckConstraint(
            f"(status = 'uploaded' AND text_source IS NULL) OR status = 'failed' "
            f"OR (status IN ({_WITH_TEXT}) AND text_source IS NOT NULL)",
            name=op.f("ck_source_documents_text_source"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(suspicious_content) = 'array' "
            "AND (suspicious_content = '[]'::jsonb OR current_extraction_id IS NOT NULL)",
            name=op.f("ck_source_documents_suspicious_content"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_source_documents_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_documents")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_source_documents_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "content_hash", name="uq_source_documents_tenant_id_content_hash"
        ),
    )
    op.create_table(
        "extractions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("field_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("origin IN ('model', 'review')", name=op.f("ck_extractions_origin")),
        sa.CheckConstraint("kind IN ('factura', 'presupuesto')", name=op.f("ck_extractions_kind")),
        sa.CheckConstraint("field_count >= 1", name=op.f("ck_extractions_field_count")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name="fk_extractions_source_document",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_extractions_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extractions")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_extractions_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "source_document_id", "id", "kind", name="uq_extractions_document"
        ),
    )
    # La extracción del modelo es una por documento: la que mide RNF-06.
    op.create_index(
        "uq_extractions_model",
        "extractions",
        ["tenant_id", "source_document_id"],
        unique=True,
        postgresql_where=sa.text("origin = 'model'"),
    )
    # La extracción vigente es del documento y de su clase.
    op.create_foreign_key(
        "fk_source_documents_current_extraction",
        "source_documents",
        "extractions",
        ["tenant_id", "id", "current_extraction_id", "kind"],
        ["tenant_id", "source_document_id", "id", "kind"],
    )
    op.create_table(
        "extraction_fields",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("extraction_id", sa.Uuid(), nullable=False),
        sa.Column("path", sa.String(length=64), nullable=False),
        sa.Column("value", sa.String(length=1000), nullable=True),
        sa.Column("confidence", sa.String(length=8), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("x0", sa.Integer(), nullable=True),
        sa.Column("top", sa.Integer(), nullable=True),
        sa.Column("x1", sa.Integer(), nullable=True),
        sa.Column("bottom", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "confidence IN ('high', 'medium', 'low')", name=op.f("ck_extraction_fields_confidence")
        ),
        sa.CheckConstraint(
            "num_nonnulls(page, x0, top, x1, bottom) IN (0, 5)",
            name=op.f("ck_extraction_fields_location_complete"),
        ),
        sa.CheckConstraint(
            "page IS NULL OR (page >= 1 AND 0 <= x0 AND x0 < x1 AND 0 <= top AND top < bottom)",
            name=op.f("ck_extraction_fields_location_area"),
        ),
        sa.CheckConstraint(
            "value IS NOT NULL OR page IS NULL", name=op.f("ck_extraction_fields_located_value")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "extraction_id"],
            ["extractions.tenant_id", "extractions.id"],
            name="fk_extraction_fields_extraction",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_extraction_fields_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id", "extraction_id", "path", name=op.f("pk_extraction_fields")
        ),
    )
    for table, until in (("historical_invoices", "due_date"), ("historical_quotes", "valid_until")):
        _create_historical_header(table, until)
    _create_historical_child(
        "historical_vat_rows",
        [
            _percentage("rate"),
            _amount("base"),
            _amount("tax"),
        ],
        checks=[
            sa.CheckConstraint(
                f"rate IS NULL OR rate {_PERCENT}", name=op.f("ck_historical_vat_rows_rate")
            )
        ],
        unique=("rate",),
    )
    _create_historical_child(
        "historical_lines",
        [
            sa.Column("description", sa.String(length=1000), nullable=False),
            sa.Column("quantity", sa.Numeric(precision=9, scale=3), nullable=True),
            sa.Column("unit", sa.String(length=1000), nullable=True),
            _amount("unit_price", nullable=True),
            _percentage("discount"),
            _amount("amount"),
            _percentage("vat_rate"),
        ],
        checks=[
            sa.CheckConstraint(
                "quantity IS NULL OR quantity > 0", name=op.f("ck_historical_lines_quantity")
            ),
            sa.CheckConstraint(
                f"(discount IS NULL OR discount {_PERCENT}) "
                f"AND (vat_rate IS NULL OR vat_rate {_PERCENT})",
                name=op.f("ck_historical_lines_percentages"),
            ),
        ],
        unique=(),
    )


def _create_historical_header(table: str, until: str) -> None:
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(length=1000), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column(until, sa.Date(), nullable=True),
        sa.Column("issuer_name", sa.String(length=1000), nullable=True),
        sa.Column("issuer_tax_id", sa.String(length=20), nullable=True),
        sa.Column("issuer_address", sa.String(length=1000), nullable=True),
        sa.Column("customer_name", sa.String(length=1000), nullable=False),
        sa.Column("customer_tax_id", sa.String(length=20), nullable=True),
        sa.Column("customer_address", sa.String(length=1000), nullable=True),
        sa.Column("reverse_charge", sa.Boolean(), nullable=False),
        _percentage("withholding_rate"),
        _amount("withholding_amount", nullable=True),
        _percentage("guarantee_rate"),
        _amount("guarantee_amount", nullable=True),
        _amount("printed_total"),
        _amount("printed_amount_due", nullable=True),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("vat_row_count", sa.Integer(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "issuer_name IS NOT NULL OR (issuer_tax_id IS NULL AND issuer_address IS NULL)",
            name=op.f(f"ck_{table}_issuer"),
        ),
        sa.CheckConstraint(
            f"(issuer_tax_id IS NULL OR issuer_tax_id ~ {_PRINTED_TAX_ID}) "
            f"AND (customer_tax_id IS NULL OR customer_tax_id ~ {_PRINTED_TAX_ID})",
            name=op.f(f"ck_{table}_tax_ids"),
        ),
        sa.CheckConstraint(
            "(withholding_amount IS NOT NULL OR withholding_rate IS NULL) "
            "AND (guarantee_amount IS NOT NULL OR guarantee_rate IS NULL)",
            name=op.f(f"ck_{table}_shares"),
        ),
        sa.CheckConstraint(
            f"(withholding_rate IS NULL OR withholding_rate {_PERCENT}) "
            f"AND (guarantee_rate IS NULL OR guarantee_rate {_PERCENT})",
            name=op.f(f"ck_{table}_share_rates"),
        ),
        sa.CheckConstraint(
            "line_count >= 1 AND vat_row_count >= 1", name=op.f(f"ck_{table}_row_counts")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name=f"fk_{table}_source_document",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=f"fk_{table}_customer",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f(f"fk_{table}_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("tenant_id", "id", name=f"uq_{table}_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "source_document_id", name=f"uq_{table}_source_document"),
    )
    op.create_index(f"ix_{table}_tenant_id_customer_id", table, ["tenant_id", "customer_id"])


def _create_historical_child(
    table: str,
    columns: list[sa.Column[object]],
    *,
    checks: list[sa.CheckConstraint],
    unique: tuple[str, ...],
) -> None:
    parents = ["tenant_id", "historical_invoice_id", "historical_quote_id"]
    constraints: list[sa.schema.SchemaItem] = [
        sa.UniqueConstraint(
            *parents,
            "position",
            name=f"uq_{table}_position",
            postgresql_nulls_not_distinct=True,
        )
    ]
    if unique:
        constraints.append(
            sa.UniqueConstraint(
                *parents, *unique, name=f"uq_{table}_rate", postgresql_nulls_not_distinct=True
            )
        )
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("historical_invoice_id", sa.Uuid(), nullable=True),
        sa.Column("historical_quote_id", sa.Uuid(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        *columns,
        sa.CheckConstraint(
            "num_nonnulls(historical_invoice_id, historical_quote_id) = 1",
            name=op.f(f"ck_{table}_one_parent"),
        ),
        sa.CheckConstraint("position >= 0", name=op.f(f"ck_{table}_position")),
        *checks,
        sa.ForeignKeyConstraint(
            ["tenant_id", "historical_invoice_id"],
            ["historical_invoices.tenant_id", "historical_invoices.id"],
            name=f"fk_{table}_invoice",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "historical_quote_id"],
            ["historical_quotes.tenant_id", "historical_quotes.id"],
            name=f"fk_{table}_quote",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f(f"fk_{table}_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        *constraints,
    )
    # La restricción única empieza por la factura; las de presupuesto necesitan
    # su propio índice (búsqueda por presupuesto y borrado en cascada).
    op.create_index(
        f"ix_{table}_tenant_id_historical_quote_id", table, ["tenant_id", "historical_quote_id"]
    )


def _secure_tables() -> None:
    # Sin FORCE, como en la 0003: el propietario no queda filtrado.
    for table, privileges in _GRANTS.items():
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON public.{table} "
            f"USING (tenant_id = {_CURRENT_TENANT}) "
            f"WITH CHECK (tenant_id = {_CURRENT_TENANT})"
        )
        op.execute(f"GRANT {privileges} ON public.{table} TO {APP_ROLE}")
    # Fusión de clientes confirmada (RF-IN-08): la única columna que cambia.
    for table in _HISTORICAL_HEADERS:
        op.execute(f"GRANT UPDATE (customer_id) ON public.{table} TO {APP_ROLE}")


def downgrade() -> None:
    # Las políticas y los triggers se van con sus tablas; las funciones, después.
    op.execute("DROP INDEX IF EXISTS public.ix_customers_name_trgm")
    for table in _GRANTS:
        op.execute(f"REVOKE ALL ON public.{table} FROM {APP_ROLE}")
    for table in _HISTORICAL_CHILDREN:
        op.drop_index(f"ix_{table}_tenant_id_historical_quote_id", table_name=table)
        op.drop_table(table)
    for table in _HISTORICAL_HEADERS:
        op.drop_index(f"ix_{table}_tenant_id_customer_id", table_name=table)
        op.drop_table(table)
    op.drop_table("extraction_fields")
    op.drop_constraint(
        "fk_source_documents_current_extraction", "source_documents", type_="foreignkey"
    )
    op.drop_index("uq_extractions_model", table_name="extractions")
    op.drop_table("extractions")
    op.drop_table("source_documents")
    for function in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{function}")
    op.execute("DROP EXTENSION IF EXISTS unaccent")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
