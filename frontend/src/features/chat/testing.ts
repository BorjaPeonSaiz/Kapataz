// Datos y servidor falso comunes de las pruebas del chat (solo los usan las pruebas).
import { source, totals } from "@/features/quotes/testing";
import type {
  Proposal,
  ProposedCorrection,
  ProposedInvoice,
  ProposedInvoiceDraft,
  ProposedPayment,
  ProposedQuote,
} from "./proposal";
import type { ChatEntity, ChatStep } from "./sse";

export const CONV_ID = "c0c0c0c0-c0c0-4c0c-8c0c-c0c0c0c0c0c0";
export const DOC_ID = "d0d0d0d0-d0d0-4d0d-8d0d-d0d0d0d0d0d0";
export const PERIOD_END = "2027-01-01T00:00:00Z";
export const PROPOSAL_ID = "a0a0a0a0-a0a0-4a0a-8a0a-a0a0a0a0a0a0";

export function entity(over: Partial<ChatEntity> = {}): ChatEntity {
  return {
    kind: "invoice",
    id: "e1111111-1111-4111-8111-111111111111",
    imported: false,
    document_type: "invoice",
    number: "F-2026-0011",
    issue_date: "2026-03-04",
    customer_name: "Marta López",
    supplier_name: null,
    quote_status: null,
    ...over,
  };
}

export function step(over: Partial<ChatStep> = {}): ChatStep {
  return { tool: "total_facturado", arguments: {}, row_count: 3, failed: false, ...over };
}

type ProposedLine = ProposedQuote["lines"][number];

/** «Punto de luz» a la mediana de 12 facturas, como el escenario de docs/01 §5. */
export function proposedLine(over: Partial<ProposedLine> = {}): ProposedLine {
  return {
    position: 1,
    description: "Punto de luz",
    quantity: "3",
    unit: "ud",
    unit_price: "45.00",
    amount: "135.00",
    is_material: false,
    price_source: source({
      kind: "history_median",
      sample_count: 12,
      min: "38.00",
      max: "52.00",
      excluded_count: 0,
    }),
    ...over,
  };
}

export function proposedQuote(over: Partial<ProposedQuote> = {}): ProposedQuote {
  return {
    title: "Crear presupuesto para Ana Gil",
    summary: "1 línea. Base: 135,00 €, sin IVA.",
    customer: { id: "c1111111-1111-4111-8111-111111111111", name: "Ana Gil", is_new: false },
    subject: null,
    lines: [proposedLine()],
    totals: totals(),
    ...over,
  };
}

export const PROPOSED_INVOICE_ID = "f1f1f1f1-f1f1-4f1f-8f1f-f1f1f1f1f1f1";

/** El borrador de una factura completa de 135,00 € de base al 10 %. */
export function proposedDraft(over: Partial<ProposedInvoiceDraft> = {}): ProposedInvoiceDraft {
  return {
    phase: "full",
    description: "Reforma de baño",
    lines: [
      {
        description: "Punto de luz",
        quantity: "3",
        unit: "ud",
        unit_price: "45.00",
        discount: null,
        amount: "135.00",
        price_source: null,
      },
    ],
    base: "135.00",
    tax: "13.50",
    total: "148.50",
    ...over,
  };
}

export function proposedInvoice(over: Partial<ProposedInvoice> = {}): ProposedInvoice {
  return {
    title: "Preparar la factura para Ana Gil",
    summary: "1 borrador. Total: 148,50 €, IVA incluido.",
    customer: { id: "c1111111-1111-4111-8111-111111111111", name: "Ana Gil", is_new: false },
    quote: { id: "b1111111-1111-4111-8111-111111111111", number: "P-2026-0015" },
    phase: "full",
    drafts: [proposedDraft()],
    warnings: [],
    ...over,
  };
}

/** La rectificativa por diferencias de un punto de luz que no se hizo. */
export function proposedCorrection(over: Partial<ProposedCorrection> = {}): ProposedCorrection {
  return {
    title: "Corregir la factura F-2026-0012",
    summary: "Un punto de luz no se hizo.",
    invoice: { id: PROPOSED_INVOICE_ID, number: "F-2026-0012" },
    customer_name: "Ana Gil",
    cause: "work_changed",
    reason: "Un punto de luz no se hizo.",
    correction_type: "difference",
    changes: [
      {
        description: "Punto de luz",
        quantity_before: "3",
        unit_price_before: "45.00",
        quantity_after: "2",
        unit_price_after: "45.00",
      },
    ],
    draft: proposedDraft({
      phase: null,
      lines: [
        {
          description: "Punto de luz",
          quantity: "-1",
          unit: "ud",
          unit_price: "45.00",
          discount: null,
          amount: "-45.00",
          price_source: null,
        },
      ],
      base: "-45.00",
      tax: "-4.50",
      total: "-49.50",
    }),
    advance: null,
    balance_after: { status: "pending", pending: "99.00", refundable: "0.00" },
    ...over,
  };
}

export function proposedPayment(over: Partial<ProposedPayment> = {}): ProposedPayment {
  return {
    title: "Apuntar un cobro de 100,00 €",
    summary: "De la factura F-2026-0012.",
    invoice: { id: PROPOSED_INVOICE_ID, number: "F-2026-0012" },
    customer_name: "Ana Gil",
    amount: "100.00",
    paid_at: "2026-12-15",
    method: "transfer",
    pending_after: "48.50",
    method_warning: false,
    ...over,
  };
}

/** Una propuesta pendiente, creada el 15/12/2026 a las 10:00 UTC (caduca a los 30 minutos). */
export function proposal(over: Partial<Proposal> = {}): Proposal {
  return {
    id: PROPOSAL_ID,
    conversation_id: CONV_ID,
    tool: "proponer_presupuesto",
    status: "pending",
    created_at: "2026-12-15T10:00:00Z",
    expires_at: "2026-12-15T10:30:00Z",
    resolved_at: null,
    executed_at: null,
    quote: proposedQuote(),
    invoice: null,
    correction: null,
    payment: null,
    result: null,
    ...over,
  };
}

const enc = new TextEncoder();

/** Un flujo SSE que la prueba alimenta a mano, como lo hace el servidor. */
export function chatStream(status = 200) {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  return {
    response: () =>
      new Response(body, { status, headers: { "content-type": "text/event-stream" } }),
    send: (event: string, data: unknown = {}) =>
      controller.enqueue(enc.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)),
    close: () => controller.close(),
    fail: (error: unknown) => controller.error(error),
  };
}

export function problem(status: number, slug: string, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify({ type: `/problemas/${slug}`, title: slug, status }), {
    status,
    headers: { "content-type": "application/problem+json", ...headers },
  });
}
