// Datos y servidor falso comunes de las pruebas del chat (solo los usan las pruebas).
import { source, totals } from "@/features/quotes/testing";
import type { Proposal, ProposedQuote } from "./proposal";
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
