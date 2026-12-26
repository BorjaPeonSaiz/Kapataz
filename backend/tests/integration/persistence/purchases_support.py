"""Compras escritas por SQL para las pruebas de las migraciones 0028 y 0030 (ADR-036).

Las filas se insertan con el rol de la aplicación y la cuenta fijada, como el
repositorio, así que también se prueban sus permisos. El documento tiene que
estar listo para aprobar y ser de un proveedor: la compra nace en la misma
transacción que lo aprueba (RN-08).
"""

from dataclasses import dataclass
from uuid import UUID, uuid4

from tests.integration.conftest import APP_ROLE, TestDatabase
from tests.integration.persistence.sql_support import Statement, run_transaction


@dataclass(frozen=True, slots=True)
class SeededPurchase:
    supplier_id: UUID
    purchase_id: UUID
    line_ids: tuple[UUID, UUID]
    vat_row_id: UUID


def supplier_insert(
    tenant_id: UUID, supplier_id: UUID, *, tax_id: str | None = "B12345674"
) -> Statement:
    kind, country = (None, None) if tax_id is None else ("nif", "ES")
    return (
        (
            "INSERT INTO suppliers (id, tenant_id, name, tax_id, tax_id_type, tax_id_country, "
            "address, created_at) VALUES (:id, :tenant, 'Suministros Pérez', :tax_id, :kind, "
            ":country, NULL, now())"
        ),
        {
            "id": supplier_id,
            "tenant": tenant_id,
            "tax_id": tax_id,
            "kind": kind,
            "country": country,
        },
    )


def approve_statement(document_id: UUID) -> Statement:
    return (
        "UPDATE source_documents SET status = 'approved', approved_at = now() WHERE id = :id",
        {"id": document_id},
    )


def purchase_statements(
    tenant_id: UUID,
    document_id: UUID,
    supplier_id: UUID,
    purchase_id: UUID,
    line_ids: tuple[UUID, UUID],
    vat_row_id: UUID,
) -> list[Statement]:
    """Una factura de compra con dos líneas y una fila de IVA (cuentas que cuadran)."""
    ids = {"tenant": tenant_id, "purchase": purchase_id}
    return [
        (
            (
                "INSERT INTO purchase_documents (id, tenant_id, source_document_id, supplier_id, "
                "kind, number, issue_date, withholding_amount, printed_total, line_count, "
                "vat_row_count, approved_at) VALUES (:purchase, :tenant, :document, :supplier, "
                "'invoice', '2026/118', DATE '2026-11-12', NULL, 14520, 2, 1, now())"
            ),
            {**ids, "document": document_id, "supplier": supplier_id},
        ),
        (
            (
                "INSERT INTO purchase_lines (id, tenant_id, purchase_document_id, position, "
                "description, item_reference, quantity, unit, unit_price, discount, amount, "
                "vat_rate) VALUES (:line, :tenant, :purchase, 0, 'Cable 2,5 mm', 'CAB-25', 100, "
                "'m', 1.2345, NULL, 12000, 21)"
            ),
            {**ids, "line": line_ids[0]},
        ),
        (
            (
                "INSERT INTO purchase_lines (id, tenant_id, purchase_document_id, position, "
                "description, item_reference, quantity, unit, unit_price, discount, amount, "
                "vat_rate) VALUES (:line, :tenant, :purchase, 1, 'Portes', NULL, NULL, NULL, NULL, "
                "NULL, 0, 21)"
            ),
            {**ids, "line": line_ids[1]},
        ),
        (
            (
                "INSERT INTO purchase_vat_rows (id, tenant_id, purchase_document_id, position, "
                "rate, base, tax) VALUES (:row, :tenant, :purchase, 0, 21, 12000, 2520)"
            ),
            {**ids, "row": vat_row_id},
        ),
    ]


def add_purchase(
    database: TestDatabase, tenant_id: UUID, document_id: UUID, *, tax_id: str | None = "B12345674"
) -> SeededPurchase:
    """Un proveedor y su factura de compra del documento ``document_id``."""
    seeded = SeededPurchase(
        supplier_id=uuid4(), purchase_id=uuid4(), line_ids=(uuid4(), uuid4()), vat_row_id=uuid4()
    )
    run_transaction(
        database,
        APP_ROLE,
        [
            supplier_insert(tenant_id, seeded.supplier_id, tax_id=tax_id),
            approve_statement(document_id),
            *purchase_statements(
                tenant_id,
                document_id,
                seeded.supplier_id,
                seeded.purchase_id,
                seeded.line_ids,
                seeded.vat_row_id,
            ),
        ],
        tenant_id=tenant_id,
    )
    return seeded
