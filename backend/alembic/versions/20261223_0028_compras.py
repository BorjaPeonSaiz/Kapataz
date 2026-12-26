"""Compras a proveedores (Bloque 9b, fase 2; ADR-036, RF-CM-01 a RF-CM-04, RN-14 a RN-16).

Tablas, aparte de las ventas: ninguna consulta de lo facturado, del precio
habitual ni de la búsqueda las lee.

- **``suppliers``**: proveedores de la cuenta, aparte de ``customers`` (el mismo
  NIF puede estar en las dos, RF-CM-02). NIF opcional y que puede ser
  extranjero: ``tax_id_type`` es ``nif`` (de España), ``nif_iva`` (de otro país
  de la UE, con su país) u ``otro`` (sin país). Único por cuenta cuando existe.
  Índice de trigramas sobre el nombre, como el de clientes, para la fusión y
  la búsqueda.
- **``purchase_documents``**: una por documento fuente confirmado como compra
  (``source_document_id`` único). Clase (``invoice``, ``delivery_note`` u
  ``offer``), proveedor, número, fecha, retención y total impreso, en céntimos
  que pueden ser negativos (un abono). Una factura lleva número, total y
  desglose; un albarán o una oferta pueden no llevarlos.
- **``purchase_lines``**: concepto, referencia del artículo, cantidad, unidad,
  precio, descuento, importe y tipo de IVA. Precio e importe pueden faltar (un
  albarán sin valorar). Índice de texto sobre el concepto y otro sobre la
  referencia, para el precio de coste (RF-CM-04).
- **``purchase_vat_rows``**: desglose por tipo de IVA (base y cuota).

Aislamiento (ADR-024): ``tenant_id``, la política ``tenant_isolation`` sin
``FORCE`` y claves foráneas compuestas ``(tenant_id, …)``. Borrar una compra
borra en cascada sus líneas y su desglose; al excluir el documento fuente la
borrará el caso de uso, en la misma transacción (RN-08, fase 4).

Solo lectura, como el histórico (ADR-017), con su propio código ``KZC01``
(también para el propietario):

- Un ``UPDATE`` de ``purchase_documents`` falla salvo que solo cambie
  ``supplier_id`` (fusión de proveedores confirmada, RF-CM-02). Uno de sus
  líneas o de su desglose falla siempre.
- Una línea o una fila del desglose solo se borra con su compra.
- Al confirmar la transacción, la compra tiene exactamente las líneas y filas
  que dicen ``line_count`` y ``vat_row_count``: no se le añade ninguna después.
- ``TRUNCATE`` rechazado con ``KZF00`` en las tres tablas de la compra, como
  en el histórico.

Lo que ata la compra a la aprobación de su documento (que esté aprobado y sea
de una clase de proveedor, y RN-08: aprobado si y solo si tiene su compra) va
con las clases nuevas de ``DocumentKind``, en la fase 4.

Permisos de ``kapataz_app``: ``suppliers``, ``SELECT`` e ``INSERT``; la compra,
``SELECT``, ``INSERT``, ``DELETE`` (la exclusión) y ``UPDATE (supplier_id)``;
líneas y desglose, ``SELECT`` e ``INSERT``.

Cada función fija ``search_path = pg_catalog, pg_temp`` y nombra sus tablas con
el esquema (S2-01, migración 0013).

**Vuelta atrás.** Borra las cuatro tablas y sus funciones: no hay código que
las escriba hasta la fase 4.

Revision ID: 0028_compras
Revises: 0027_rol_de_la_voz
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028_compras"
down_revision: str | Sequence[str] | None = "0027_rol_de_la_voz"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "kapataz_app"
_CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
_ERRCODE = "KZC01"
_HEADER = "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS"
_DEFERRED = "DEFERRABLE INITIALLY DEFERRED"

_GRANTS: dict[str, str] = {
    "suppliers": "SELECT, INSERT",
    "purchase_documents": "SELECT, INSERT, DELETE",
    "purchase_lines": "SELECT, INSERT",
    "purchase_vat_rows": "SELECT, INSERT",
}
_CHILDREN = ("purchase_lines", "purchase_vat_rows")
_KINDS = "('invoice', 'delivery_note', 'offer')"
_PRINTED_TAX_ID = "'^[A-Z0-9]{1,20}$'"
_PERCENT = "BETWEEN 0 AND 100"
# Como en ``chunks`` y las líneas de las ventas: español sin acentos.
_LINE_SEARCH_VECTOR = "to_tsvector('kapataz_es'::regconfig, description::text)"

# RF-CM-02: la compra es lo impreso y no cambia; solo se reasigna el proveedor
# al confirmar una fusión. Corregir es excluir y volver a confirmar (RN-08).
_PURCHASE_READ_ONLY = f"""
CREATE FUNCTION public.purchase_read_only() {_HEADER} $$
BEGIN
    IF to_jsonb(NEW) - 'supplier_id' IS DISTINCT FROM to_jsonb(OLD) - 'supplier_id' THEN
        RAISE EXCEPTION 'ADR-036: una compra no se modifica; solo cambia su proveedor.'
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN NEW;
END;
$$
"""

_PURCHASE_ROW_IMMUTABLE = f"""
CREATE FUNCTION public.purchase_row_immutable() {_HEADER} $$
BEGIN
    RAISE EXCEPTION 'ADR-036: % no se modifica.', TG_TABLE_NAME
        USING ERRCODE = '{_ERRCODE}';
END;
$$
"""

# Borrar una sola línea sería modificar la compra. En la cascada, la cabecera
# ya no está cuando se borran sus filas.
_PURCHASE_ROW_DELETED_WITH_PARENT = f"""
CREATE FUNCTION public.purchase_row_deleted_with_parent() {_HEADER} $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.purchase_documents p
               WHERE p.tenant_id = OLD.tenant_id AND p.id = OLD.purchase_document_id) THEN
        RAISE EXCEPTION 'ADR-036: % solo se borra junto con su compra.', TG_TABLE_NAME
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN OLD;
END;
$$
"""

# Al confirmar: la compra tiene exactamente las filas que dice tener. La
# disparan la cabecera y cada fila; si la cabecera ya no está, se borró en la
# misma transacción y no hay nada que comprobar.
_PURCHASE_COMPLETE = f"""
CREATE FUNCTION public.purchase_document_complete() {_HEADER} $$
DECLARE
    purchase public.purchase_documents%ROWTYPE;
    purchase_id uuid;
    lines integer;
    vat_rows integer;
BEGIN
    IF TG_TABLE_NAME = 'purchase_documents' THEN
        purchase_id := NEW.id;
    ELSE
        purchase_id := NEW.purchase_document_id;
    END IF;
    SELECT * INTO purchase FROM public.purchase_documents p
        WHERE p.tenant_id = NEW.tenant_id AND p.id = purchase_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT count(*) INTO lines FROM public.purchase_lines l
        WHERE l.tenant_id = purchase.tenant_id AND l.purchase_document_id = purchase.id;
    SELECT count(*) INTO vat_rows FROM public.purchase_vat_rows v
        WHERE v.tenant_id = purchase.tenant_id AND v.purchase_document_id = purchase.id;
    IF lines <> purchase.line_count OR vat_rows <> purchase.vat_row_count THEN
        RAISE EXCEPTION 'ADR-036: la compra no cuadra: % líneas de % y % filas de IVA de %.',
            lines, purchase.line_count, vat_rows, purchase.vat_row_count
            USING ERRCODE = '{_ERRCODE}';
    END IF;
    RETURN NULL;
END;
$$
"""

_FUNCTIONS = (
    "purchase_read_only()",
    "purchase_row_immutable()",
    "purchase_row_deleted_with_parent()",
    "purchase_document_complete()",
)

_TRIGGERS = (
    (
        "CREATE TRIGGER purchase_documents_read_only BEFORE UPDATE "
        "ON public.purchase_documents FOR EACH ROW "
        "EXECUTE FUNCTION public.purchase_read_only()"
    ),
    (
        f"CREATE CONSTRAINT TRIGGER purchase_documents_complete AFTER INSERT "
        f"ON public.purchase_documents {_DEFERRED} FOR EACH ROW "
        f"EXECUTE FUNCTION public.purchase_document_complete()"
    ),
    *(
        trigger
        for table in _CHILDREN
        for trigger in (
            (
                f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON public.{table} "
                "FOR EACH ROW EXECUTE FUNCTION public.purchase_row_immutable()"
            ),
            (
                f"CREATE TRIGGER {table}_deleted_with_parent BEFORE DELETE ON public.{table} "
                "FOR EACH ROW EXECUTE FUNCTION public.purchase_row_deleted_with_parent()"
            ),
            (
                f"CREATE CONSTRAINT TRIGGER {table}_complete AFTER INSERT ON public.{table} "
                f"{_DEFERRED} FOR EACH ROW EXECUTE FUNCTION public.purchase_document_complete()"
            ),
        )
    ),
    *(
        f"CREATE TRIGGER {table}_reject_truncate BEFORE TRUNCATE ON public.{table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.reject_truncate_of_fiscal_table()"
        for table in ("purchase_documents", *_CHILDREN)
    ),
)


def _amount(name: str, *, nullable: bool = False) -> sa.Column[int]:
    return sa.Column(name, sa.Integer(), nullable=nullable)


def _percentage(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.Numeric(precision=5, scale=2), nullable=True)


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id"], ["tenants.id"], name=op.f(f"fk_{table}_tenant_id_tenants")
    )


def _parent_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "purchase_document_id"],
        ["purchase_documents.tenant_id", "purchase_documents.id"],
        name=f"fk_{table}_purchase_document",
        ondelete="CASCADE",
    )


def upgrade() -> None:
    _create_suppliers()
    _create_purchase_documents()
    _create_children()
    for table, privileges in _GRANTS.items():
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON public.{table} "
            f"USING (tenant_id = {_CURRENT_TENANT}) "
            f"WITH CHECK (tenant_id = {_CURRENT_TENANT})"
        )
        op.execute(f"GRANT {privileges} ON public.{table} TO {APP_ROLE}")
    # Fusión de proveedores confirmada (RF-CM-02): la única columna que cambia.
    op.execute(f"GRANT UPDATE (supplier_id) ON public.purchase_documents TO {APP_ROLE}")
    for function in (
        _PURCHASE_READ_ONLY,
        _PURCHASE_ROW_IMMUTABLE,
        _PURCHASE_ROW_DELETED_WITH_PARENT,
        _PURCHASE_COMPLETE,
    ):
        op.execute(function)
    for trigger in _TRIGGERS:
        op.execute(trigger)


def _create_suppliers() -> None:
    op.create_table(
        "suppliers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("tax_id", sa.String(length=20), nullable=True),
        sa.Column("tax_id_type", sa.String(length=8), nullable=True),
        sa.Column("tax_id_country", sa.String(length=2), nullable=True),
        sa.Column("address", sa.String(length=250), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "name = btrim(name) AND name <> ''", name=op.f("ck_suppliers_name_not_blank")
        ),
        sa.CheckConstraint(
            "(tax_id IS NULL AND tax_id_type IS NULL AND tax_id_country IS NULL) "
            f"OR (tax_id IS NOT NULL AND tax_id ~ {_PRINTED_TAX_ID} AND ("
            "(tax_id_type = 'nif' AND tax_id_country = 'ES' AND length(tax_id) = 9) "
            "OR (tax_id_type = 'nif_iva' AND tax_id_country ~ '^[A-Z]{2}$' "
            "AND tax_id_country <> 'ES') "
            "OR (tax_id_type = 'otro' AND tax_id_country IS NULL)))",
            name=op.f("ck_suppliers_tax_id"),
        ),
        _tenant_fk("suppliers"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suppliers")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_suppliers_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "tax_id", name="uq_suppliers_tenant_id_tax_id"),
    )
    # Fusión y búsqueda por nombre, con la clave de los clientes (0005).
    op.execute(
        "CREATE INDEX ix_suppliers_name_trgm ON public.suppliers "
        "USING gin (public.customer_name_key(name) public.gin_trgm_ops)"
    )


def _create_purchase_documents() -> None:
    table = "purchase_documents"
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("number", sa.String(length=1000), nullable=True),
        sa.Column("issue_date", sa.Date(), nullable=False),
        _amount("withholding_amount", nullable=True),
        _amount("printed_total", nullable=True),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("vat_row_count", sa.Integer(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"kind IN {_KINDS}", name=op.f(f"ck_{table}_kind")),
        sa.CheckConstraint(
            "line_count >= 1 AND vat_row_count >= 0", name=op.f(f"ck_{table}_row_counts")
        ),
        # Lo que suma en el total comprado (RN-16) no puede faltar en una factura.
        sa.CheckConstraint(
            "kind <> 'invoice' "
            "OR (number IS NOT NULL AND printed_total IS NOT NULL AND vat_row_count >= 1)",
            name=op.f(f"ck_{table}_invoice_complete"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name=f"fk_{table}_source_document",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name=f"fk_{table}_supplier",
        ),
        _tenant_fk(table),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("tenant_id", "id", name=f"uq_{table}_tenant_id_id"),
        # Una compra por documento (ADR-036).
        sa.UniqueConstraint("tenant_id", "source_document_id", name=f"uq_{table}_source_document"),
    )
    # Filtros de la pantalla de compras y del total comprado: proveedor y periodo.
    op.create_index(f"ix_{table}_tenant_id_supplier_id", table, ["tenant_id", "supplier_id"])
    op.create_index(f"ix_{table}_tenant_id_issue_date", table, ["tenant_id", "issue_date"])


def _create_children() -> None:
    op.create_table(
        "purchase_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("purchase_document_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("item_reference", sa.String(length=1000), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=9, scale=3), nullable=True),
        sa.Column("unit", sa.String(length=1000), nullable=True),
        _amount("unit_price", nullable=True),
        _percentage("discount"),
        _amount("amount", nullable=True),
        _percentage("vat_rate"),
        sa.CheckConstraint("position >= 0", name=op.f("ck_purchase_lines_position")),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity > 0", name=op.f("ck_purchase_lines_quantity")
        ),
        sa.CheckConstraint(
            f"(discount IS NULL OR discount {_PERCENT}) "
            f"AND (vat_rate IS NULL OR vat_rate {_PERCENT})",
            name=op.f("ck_purchase_lines_percentages"),
        ),
        _parent_fk("purchase_lines"),
        _tenant_fk("purchase_lines"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_lines")),
        sa.UniqueConstraint(
            "tenant_id", "purchase_document_id", "position", name="uq_purchase_lines_position"
        ),
    )
    op.create_index(
        "ix_purchase_lines_description_search",
        "purchase_lines",
        [sa.text(_LINE_SEARCH_VECTOR)],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_purchase_lines_tenant_id_item_reference",
        "purchase_lines",
        ["tenant_id", "item_reference"],
        postgresql_where=sa.text("item_reference IS NOT NULL"),
    )
    op.create_table(
        "purchase_vat_rows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("purchase_document_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        _percentage("rate"),
        _amount("base"),
        _amount("tax"),
        sa.CheckConstraint("position >= 0", name=op.f("ck_purchase_vat_rows_position")),
        sa.CheckConstraint(
            f"rate IS NULL OR rate {_PERCENT}", name=op.f("ck_purchase_vat_rows_rate")
        ),
        _parent_fk("purchase_vat_rows"),
        _tenant_fk("purchase_vat_rows"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_vat_rows")),
        sa.UniqueConstraint(
            "tenant_id", "purchase_document_id", "position", name="uq_purchase_vat_rows_position"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "purchase_document_id",
            "rate",
            name="uq_purchase_vat_rows_rate",
            postgresql_nulls_not_distinct=True,
        ),
    )


def downgrade() -> None:
    # Políticas, índices y triggers se van con sus tablas; las funciones, después.
    for table in (*_CHILDREN, "purchase_documents", "suppliers"):
        op.drop_table(table)
    for function in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{function}")
