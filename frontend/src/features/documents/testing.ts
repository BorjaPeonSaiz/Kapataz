// Datos de prueba comunes de la importación de documentos (solo los usan las pruebas).
import type { DocumentDetail, DocumentSummary, ReviewReason } from "./api";

export const DOC_ID = "d1111111-1111-4111-8111-111111111111";

export function reason(over: Partial<ReviewReason> = {}): ReviewReason {
  return {
    code: "linea_no_cuadra",
    severity: "needs_acknowledgment",
    detail: "",
    field: "lines[0].amount",
    printed: "100.00",
    expected: "90.00",
    difference: "10.00",
    ...over,
  };
}

/** El resumen de una factura de proveedor para su tarjeta. */
export const card: NonNullable<DocumentSummary["card"]> = {
  extraction_id: "e2222222-2222-4222-8222-222222222222",
  issuer: "Suministros Pérez",
  number: "2026/118",
  issue_date: "2026-11-12",
  total: "184.30",
};

export function summary(id: string, over: Partial<DocumentSummary> = {}): DocumentSummary {
  return {
    id,
    filename: `${id}.pdf`,
    status: "needs_review",
    origin: "pdf",
    kind: "factura",
    uploaded_at: "2026-11-25T10:00:00Z",
    approved_at: null,
    discarded_as: null,
    discard_reason: null,
    failure: null,
    failure_message: null,
    failure_retriable: null,
    review_reason_count: 0,
    card: null,
    quick_confirm: false,
    ...over,
  };
}

export function detail(over: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    ...summary(DOC_ID, { filename: "factura.pdf" }),
    text_source: "pdf_text",
    review_reasons: [],
    suspicious_content: [],
    customer: null,
    supplier: null,
    issuer_doubt: null,
    duplicate_of: null,
    extraction: {
      id: "e1111111-1111-4111-8111-111111111111",
      origin: "model",
      kind: "factura",
      created_at: "2026-11-25T10:00:00Z",
      values: {
        number: "F-1",
        issue_date: "2026-11-01",
        total: "210.00",
        issuer: { name: "Emisor SL", tax_id: "B12345674", address: null },
        customer: { name: "Cliente SA", tax_id: "A58818501", address: null },
        lines: [],
        vat_breakdown: [],
      },
      fields: [],
    },
    ...over,
  };
}
