import { describe, expect, it } from "vitest";
import { readSse } from "@/lib/sse";
import { toChatEvent } from "./sse";
import { CONV_ID, DOC_ID, PERIOD_END, entity, proposal, proposedQuote } from "./testing";

const ev = (event: string, data: unknown) => ({ event, data: JSON.stringify(data) });

function streamOf(chunks: Array<string | Uint8Array>): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(typeof c === "string" ? enc.encode(c) : c);
      controller.close();
    },
  });
}

async function collect(chunks: Array<string | Uint8Array>) {
  const out = [];
  for await (const ev of readSse(streamOf(chunks))) out.push(toChatEvent(ev));
  return out;
}

describe("eventos del chat", () => {
  it("evento error con detalle y evento done req('RF-CO-01')", async () => {
    const out = await collect([
      'event: error\ndata: {"detail":"sin servicio"}\n\n',
      "event: done\ndata: {}\n\n",
    ]);
    expect(out).toEqual([
      { kind: "error", code: "unknown", detail: "sin servicio", periodEnd: null },
      { kind: "done" },
    ]);
  });

  it("los tokens llegan como texto aunque se corten en mitad req('RF-CO-01')", async () => {
    const out = await collect(["event: token\nda", 'ta: {"text":"Hola"}\n\n']);
    expect(out).toEqual([{ kind: "token", text: "Hola" }]);
  });
});

describe("toChatEvent", () => {
  it("datos mal formados o evento desconocido no rompen req('RF-CO-01')", () => {
    expect(toChatEvent({ event: "token", data: "no es json" })).toEqual({ kind: "unknown" });
    expect(toChatEvent({ event: "otro", data: "{}" })).toEqual({ kind: "unknown" });
    expect(toChatEvent({ event: "error", data: "" })).toEqual({
      kind: "error",
      code: "unknown",
      detail: "",
      periodEnd: null,
    });
  });

  it("conversation, tool y done traen lo que dice el contrato req('RF-CO-01')", () => {
    expect(toChatEvent(ev("conversation", { conversation_id: CONV_ID }))).toEqual({
      kind: "conversation",
      conversationId: CONV_ID,
    });
    expect(toChatEvent(ev("tool", { tool: "total_facturado" }))).toEqual({
      kind: "tool",
      tool: "total_facturado",
    });
    expect(toChatEvent(ev("tool", {}))).toEqual({ kind: "unknown" });
    expect(toChatEvent(ev("conversation", {}))).toEqual({ kind: "unknown" });
  });

  it("step lleva los parámetros con el cliente como entidad y descarta lo que no encaja req('RF-CO-07')", () => {
    const customer = entity({ kind: "customer", number: null, issue_date: null });
    const out = toChatEvent(
      ev("step", {
        tool: "total_facturado",
        arguments: { cliente_id: customer, desde: "2026-01-01", limite: 5, solo: true, raro: [1] },
        row_count: 12,
        failed: false,
      }),
    );
    expect(out).toEqual({
      kind: "step",
      step: {
        tool: "total_facturado",
        arguments: { cliente_id: customer, desde: "2026-01-01", limite: 5, solo: true },
        row_count: 12,
        failed: false,
      },
    });
    expect(toChatEvent(ev("step", { arguments: {} }))).toEqual({ kind: "unknown" });
  });

  it("step fallido no trae filas req('RF-CO-07')", () => {
    const out = toChatEvent(ev("step", { tool: "listar_facturas", row_count: null, failed: true }));
    expect(out).toMatchObject({ kind: "step", step: { row_count: null, failed: true } });
  });

  it("sources conserva el orden y marca si hay más; ignora lo que no es una entidad req('RF-CO-03')", () => {
    const a = entity({ id: "a1111111-1111-4111-8111-111111111111" });
    const b = entity({ kind: "document", id: DOC_ID, imported: true });
    const out = toChatEvent(
      ev("sources", { sources: [a, { kind: "otra", id: "x" }, b], truncated: true }),
    );
    expect(out).toEqual({ kind: "sources", sources: [a, b], truncated: true });
  });

  it("sources admite proveedores y compras; una clase de documento desconocida va a null req('RF-CM-03')", () => {
    const supplier = entity({ kind: "supplier", customer_name: null, supplier_name: "Pérez" });
    const note = entity({ kind: "purchase", document_type: "delivery_note" });
    const odd = { ...entity({ kind: "purchase" }), document_type: "otra" };
    expect(toChatEvent(ev("sources", { sources: [supplier, note, odd] }))).toEqual({
      kind: "sources",
      sources: [supplier, note, { ...odd, document_type: null }],
      truncated: false,
    });
  });

  it("usage trae porcentaje, aviso y renovación req('RF-UC-01')", () => {
    const usage = {
      percent_used: 83,
      near_limit: true,
      limit_reached: false,
      period_end: PERIOD_END,
    };
    expect(toChatEvent(ev("usage", usage))).toEqual({ kind: "usage", usage });
    expect(toChatEvent(ev("usage", { near_limit: true }))).toEqual({ kind: "unknown" });
  });

  it("error distingue límite, no disponible y otro por su código req('RF-UC-02')", () => {
    expect(
      toChatEvent(ev("error", { code: "limit_reached", detail: "x", period_end: PERIOD_END })),
    ).toEqual({ kind: "error", code: "limit_reached", detail: "x", periodEnd: PERIOD_END });
    expect(toChatEvent(ev("error", { code: "unavailable", detail: "" }))).toMatchObject({
      code: "unavailable",
    });
    expect(toChatEvent(ev("error", { code: "other", detail: "" }))).toMatchObject({
      code: "other",
    });
    expect(toChatEvent(ev("error", { code: "nuevo", detail: "y" }))).toMatchObject({
      code: "unknown",
      detail: "y",
    });
  });
});

describe("evento de propuesta", () => {
  it("llega entera; sin título, resumen o líneas no se puede confirmar req('RF-PR-03') req('RN-04')", () => {
    expect(toChatEvent(ev("proposal", proposal()))).toEqual({
      kind: "proposal",
      proposal: proposal(),
    });
    for (const broken of [{ title: "" }, { summary: "" }, { lines: [] }]) {
      const quote = { ...proposedQuote(), ...broken };
      expect(toChatEvent(ev("proposal", { ...proposal(), quote }))).toEqual({
        kind: "proposal",
        proposal: proposal({ quote: null }),
      });
    }
  });

  it("sin identificador, caducidad o estado conocido se ignora req('RN-04')", () => {
    for (const broken of [{ id: null }, { expires_at: "" }, { status: "otro" }]) {
      expect(toChatEvent(ev("proposal", { ...proposal(), ...broken })).kind).toBe("unknown");
    }
    expect(toChatEvent({ event: "proposal", data: "no es json" }).kind).toBe("unknown");
  });
});
