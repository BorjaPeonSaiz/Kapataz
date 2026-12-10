// Datos y servidor falso comunes de las pruebas del chat (solo los usan las pruebas).
import type { ChatEntity, ChatStep } from "./sse";

export const CONV_ID = "c0c0c0c0-c0c0-4c0c-8c0c-c0c0c0c0c0c0";
export const DOC_ID = "d0d0d0d0-d0d0-4d0d-8d0d-d0d0d0d0d0d0";
export const PERIOD_END = "2027-01-01T00:00:00Z";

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
