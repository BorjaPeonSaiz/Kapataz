"""Documentos de proveedor y su compra (Bloque 9b, fase 4; RF-IN-02, RN-08, RN-14, ADR-036).

- **Clases nuevas** en ``source_documents.kind`` y ``extractions.kind``:
  ``factura_proveedor``, ``albaran_proveedor`` y ``oferta_proveedor`` (las dos
  columnas pasan a 20 caracteres). ``discarded_as`` deja de admitir las dos de
  proveedor: ya no son un motivo de descarte. Los descartados que lo eran pasan
  a ``desconocido`` y se recuperan reclasificándolos (``docs/10`` §2).
- **Emisor dudoso** (RN-14): ``issuer_doubt`` guarda por qué no está claro de
  quién es el documento, y ``kind_chosen``, que el usuario ya ha elegido la
  clase. Un documento con duda no puede estar listo ni aprobado
  (``ck_source_documents_issuer_doubt``).
- **RN-08 ampliada**, con el mismo código ``KZF08``: un documento aprobado
  tiene su histórico, si es propio, o su compra, si es de un proveedor, y nunca
  las dos cosas; uno sin aprobar, ninguna. Una compra solo nace de un documento
  aprobado de su clase (``purchase_insert_bound``), como el histórico.
- **Precio con cuatro decimales** (R9b-04): ``purchase_lines.unit_price`` pasa
  de céntimos a ``numeric(12, 4)``, en euros.
- **Cada línea de una factura de compra tiene importe** (S9b-07), que es lo que
  suma. Y ``purchase_document_complete`` no da por buena una compra que no ve:
  si al confirmar la cuenta fijada ya no es la de la compra, RLS la esconde y
  falla en vez de pasar.

``kapataz_app`` no necesita permisos nuevos: enlazar con un proveedor que ya
existe al confirmar no cambia ``suppliers``.

**Vuelta atrás.** Falla si hay algún documento con una clase de proveedor, y
con él cualquier compra: el esquema anterior no los admite.

Revision ID: 0030_compras_confirmadas
Revises: 0029_fotos
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030_compras_confirmadas"
down_revision: str | Sequence[str] | None = "0029_fotos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HEADER = "RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS"
_DEFERRED = "DEFERRABLE INITIALLY DEFERRED"
_SUPPLIER_KINDS = "'factura_proveedor', 'albaran_proveedor', 'oferta_proveedor'"
_OLD_OTHERS = "'carta_comunidad', 'hoja_de_pedido', 'parte_de_trabajo', 'desconocido'"
_SUPPLIER_OTHERS = "'albaran_proveedor', 'factura_proveedor'"
_DOUBTS = (
    "'no_professional_tax_id', 'issuer_tax_id_missing', 'issuer_tax_id_not_valid', "
    "'issuer_is_not_professional', 'issuer_is_professional', 'recipient_is_not_professional'"
)

_PURCHASE_INSERT_BOUND = f"""
CREATE FUNCTION public.purchase_insert_bound() {_HEADER} $$
DECLARE
    document public.source_documents%ROWTYPE;
BEGIN
    SELECT * INTO document FROM public.source_documents d
        WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.source_document_id;
    IF NOT FOUND OR document.status IS DISTINCT FROM 'approved' THEN
        RAISE EXCEPTION 'RN-08: una compra solo nace de un documento aprobado.'
            USING ERRCODE = 'KZF08';
    END IF;
    IF document.kind IS DISTINCT FROM (CASE NEW.kind
            WHEN 'invoice' THEN 'factura_proveedor'
            WHEN 'delivery_note' THEN 'albaran_proveedor'
            WHEN 'offer' THEN 'oferta_proveedor' END) THEN
        RAISE EXCEPTION 'RN-08: el documento no es de la clase de la compra.'
            USING ERRCODE = 'KZF08';
    END IF;
    RETURN NULL;
END;
$$
"""


def _consistent(*, purchases: bool) -> str:
    """RN-08 al confirmar: la de la 0005, con las compras o como estaba."""
    declare = "purchases integer;" if purchases else ""
    count = (
        """
    SELECT count(*) INTO purchases FROM public.purchase_documents p
        WHERE p.tenant_id = document.tenant_id AND p.source_document_id = document.id;"""
        if purchases
        else ""
    )
    none = " AND purchases = 0" if purchases else ""
    own = f"""(document.kind = 'factura' AND invoices = 1 AND quotes = 0{none})
            OR (document.kind = 'presupuesto' AND quotes = 1 AND invoices = 0{none})"""
    bought = (
        f"""
            OR (document.kind IN ({_SUPPLIER_KINDS})
                AND purchases = 1 AND invoices = 0 AND quotes = 0)"""
        if purchases
        else ""
    )
    total = "invoices + quotes + purchases" if purchases else "invoices + quotes"
    what = "su histórico o su compra" if purchases else "su histórico"
    nothing = "histórico ni compra" if purchases else "histórico"
    return f"""
CREATE OR REPLACE FUNCTION public.source_document_historical_consistent() {_HEADER} $$
DECLARE
    document_id uuid;
    document public.source_documents%ROWTYPE;
    invoices integer;
    quotes integer;
    {declare}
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
        WHERE h.tenant_id = document.tenant_id AND h.source_document_id = document.id;{count}
    IF document.status = 'approved' THEN
        IF {own}{bought} THEN
            RETURN NULL;
        END IF;
        RAISE EXCEPTION 'RN-08: un documento aprobado tiene {what}.'
            USING ERRCODE = 'KZF08';
    END IF;
    IF {total} > 0 THEN
        RAISE EXCEPTION 'RN-08: un documento que no está aprobado no tiene {nothing}.'
            USING ERRCODE = 'KZF08';
    END IF;
    RETURN NULL;
END;
$$
"""


def _complete(*, strict: bool) -> str:
    """Las cuentas de una compra al confirmar: la de la 0028, más estricta o como estaba."""
    hidden = (
        """
        -- RLS la esconde si la cuenta fijada ya no es la suya: no es que no esté.
        IF row_security_active('public.purchase_documents')
            AND NULLIF(current_setting('app.tenant_id', true), '')::uuid
                IS DISTINCT FROM NEW.tenant_id THEN
            RAISE EXCEPTION 'ADR-036: la compra se confirma con su cuenta fijada.'
                USING ERRCODE = 'KZC01';
        END IF;"""
        if strict
        else ""
    )
    amounts = (
        """
    IF purchase.kind = 'invoice' AND EXISTS (SELECT 1 FROM public.purchase_lines l
            WHERE l.tenant_id = purchase.tenant_id AND l.purchase_document_id = purchase.id
            AND l.amount IS NULL) THEN
        RAISE EXCEPTION 'ADR-036: cada línea de una factura de compra tiene importe.'
            USING ERRCODE = 'KZC01';
    END IF;"""
        if strict
        else ""
    )
    return f"""
CREATE OR REPLACE FUNCTION public.purchase_document_complete() {_HEADER} $$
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
    IF NOT FOUND THEN{hidden}
        RETURN NULL;
    END IF;
    SELECT count(*) INTO lines FROM public.purchase_lines l
        WHERE l.tenant_id = purchase.tenant_id AND l.purchase_document_id = purchase.id;
    SELECT count(*) INTO vat_rows FROM public.purchase_vat_rows v
        WHERE v.tenant_id = purchase.tenant_id AND v.purchase_document_id = purchase.id;
    IF lines <> purchase.line_count OR vat_rows <> purchase.vat_row_count THEN
        RAISE EXCEPTION 'ADR-036: la compra no cuadra: % líneas de % y % filas de IVA de %.',
            lines, purchase.line_count, vat_rows, purchase.vat_row_count
            USING ERRCODE = 'KZC01';
    END IF;{amounts}
    RETURN NULL;
END;
$$
"""


_DOWNGRADE_GUARD = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.source_documents WHERE kind IN ({_SUPPLIER_KINDS}))
        OR EXISTS (SELECT 1 FROM public.extractions WHERE kind IN ({_SUPPLIER_KINDS})) THEN
        RAISE EXCEPTION 'La 0030 no se deshace: hay documentos de proveedor'
            USING ERRCODE = 'KZF00';
    END IF;
END
$$
"""


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, condition)


def _kind_columns(length: int, previous: int) -> None:
    for table, nullable in (("source_documents", True), ("extractions", False)):
        op.alter_column(
            table,
            "kind",
            type_=sa.String(length=length),
            existing_type=sa.String(length=previous),
            existing_nullable=nullable,
        )


def upgrade() -> None:
    _kind_columns(20, 16)
    _replace_check(
        "source_documents",
        "ck_source_documents_kind",
        f"kind IS NULL OR kind IN ('factura', 'presupuesto', {_SUPPLIER_KINDS}, 'otro')",
    )
    _replace_check(
        "extractions",
        "ck_extractions_kind",
        f"kind IN ('factura', 'presupuesto', {_SUPPLIER_KINDS})",
    )
    op.execute(
        "UPDATE public.source_documents SET discarded_as = 'desconocido' "
        f"WHERE discarded_as IN ({_SUPPLIER_OTHERS})"
    )
    _replace_check(
        "source_documents",
        "ck_source_documents_discarded_as_values",
        f"discarded_as IS NULL OR discarded_as IN ({_OLD_OTHERS})",
    )

    op.add_column(
        "source_documents",
        sa.Column("kind_chosen", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Un documento leído con clase es el que el usuario rescató indicándola.
    op.execute(
        "UPDATE public.source_documents SET kind_chosen = true "
        "WHERE status = 'read' AND kind IS NOT NULL"
    )
    op.add_column(
        "source_documents", sa.Column("issuer_doubt", sa.String(length=32), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_source_documents_issuer_doubt"),
        "source_documents",
        f"issuer_doubt IS NULL OR (issuer_doubt IN ({_DOUBTS}) "
        "AND status IN ('needs_review', 'excluded') "
        "AND current_extraction_id IS NOT NULL AND NOT kind_chosen)",
    )

    op.alter_column(
        "purchase_lines",
        "unit_price",
        type_=sa.Numeric(precision=12, scale=4),
        existing_type=sa.Integer(),
        existing_nullable=True,
        postgresql_using="unit_price::numeric / 100",
    )

    op.execute(_consistent(purchases=True))
    op.execute(_complete(strict=True))
    op.execute(_PURCHASE_INSERT_BOUND)
    op.execute(
        "CREATE TRIGGER purchase_documents_insert_bound AFTER INSERT "
        "ON public.purchase_documents FOR EACH ROW "
        "EXECUTE FUNCTION public.purchase_insert_bound()"
    )
    op.execute(
        f"CREATE CONSTRAINT TRIGGER purchase_documents_document_consistent "
        f"AFTER DELETE ON public.purchase_documents {_DEFERRED} FOR EACH ROW "
        f"EXECUTE FUNCTION public.source_document_historical_consistent()"
    )


def downgrade() -> None:
    op.execute(_DOWNGRADE_GUARD)
    op.execute("DROP TRIGGER purchase_documents_document_consistent ON public.purchase_documents")
    op.execute("DROP TRIGGER purchase_documents_insert_bound ON public.purchase_documents")
    op.execute("DROP FUNCTION public.purchase_insert_bound()")
    op.execute(_complete(strict=False))
    op.execute(_consistent(purchases=False))
    # Sin documentos de proveedor no hay compras: la tabla está vacía.
    op.alter_column(
        "purchase_lines",
        "unit_price",
        type_=sa.Integer(),
        existing_type=sa.Numeric(precision=12, scale=4),
        existing_nullable=True,
        postgresql_using="(unit_price * 100)::integer",
    )
    op.drop_constraint(op.f("ck_source_documents_issuer_doubt"), "source_documents", type_="check")
    op.drop_column("source_documents", "issuer_doubt")
    op.drop_column("source_documents", "kind_chosen")
    _replace_check(
        "source_documents",
        "ck_source_documents_discarded_as_values",
        f"discarded_as IS NULL OR discarded_as IN ({_SUPPLIER_OTHERS}, {_OLD_OTHERS})",
    )
    _replace_check("extractions", "ck_extractions_kind", "kind IN ('factura', 'presupuesto')")
    _replace_check(
        "source_documents",
        "ck_source_documents_kind",
        "kind IS NULL OR kind IN ('factura', 'presupuesto', 'otro')",
    )
    _kind_columns(16, 20)
