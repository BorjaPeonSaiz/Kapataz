import { describe, expect, it } from "vitest";
import { readSse } from "@/lib/sse";
import { toChatEvent } from "./sse";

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
    expect(out).toEqual([{ kind: "error", detail: "sin servicio" }, { kind: "done" }]);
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
    expect(toChatEvent({ event: "error", data: "" })).toEqual({ kind: "error", detail: "" });
  });
});
