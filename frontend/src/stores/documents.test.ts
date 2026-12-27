import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { PROBLEM } from "@/api/problem";
import { listAllDocuments, type DocumentSummary } from "@/features/documents/api";
import { useDocumentsStore } from "./documents";
import { useSessionStore } from "./session";
import { testUser } from "@/test/user";

const enc = new TextEncoder();
const ID_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const ID_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

function doc(id: string, over: Partial<DocumentSummary> = {}): DocumentSummary {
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

const page = (items: DocumentSummary[], next: string | null = null) =>
  new Response(JSON.stringify({ items, next_cursor: next }), {
    status: 200,
    headers: { "content-type": "application/json" },
  });

/** Un flujo SSE que el test alimenta a mano. */
function sseStream() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  return {
    response: new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } }),
    send: (event: string, data: unknown = {}) =>
      controller.enqueue(enc.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)),
    close: () => controller.close(),
  };
}

type Route = (req: Request) => Response | Promise<Response>;
function route(handlers: { list: Route; events: Route; other?: Route }) {
  fetchMock.mockImplementation((req: Request) => {
    const url = new URL(req.url);
    if (url.pathname === "/api/documents/events") return handlers.events(req);
    if (url.pathname === "/api/documents" && req.method === "GET") return handlers.list(req);
    return handlers.other ? handlers.other(req) : Promise.reject(new Error("sin ruta"));
  });
}

const calls = (path: string) =>
  fetchMock.mock.calls.filter(([r]) => new URL((r as Request).url).pathname === path);

describe("store de documentos", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    fetchMock.mockReset();
    document.cookie = "kapataz_csrf=token";
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("ready relee el listado y document actualiza el estado sin releerlo req('RF-IN-06')", async () => {
    const stream = sseStream();
    route({
      list: () => page([doc(ID_A), doc(ID_B)]),
      events: () => stream.response,
    });
    const store = useDocumentsStore();
    void store.connect();
    stream.send("ready");
    await vi.waitFor(() => expect(store.items).toHaveLength(2));
    expect(store.connected).toBe(true);

    stream.send("document", {
      id: ID_A,
      status: "approved",
      kind: "factura",
      discarded_as: null,
      failure: null,
    });
    await vi.waitFor(() => expect(store.items.find((d) => d.id === ID_A)?.status).toBe("approved"));
    expect(calls("/api/documents")).toHaveLength(1);
    store.disconnect();
  });

  it("al quedar listo relee solo ese documento, sin perder lo que trajo «Ver más» req('RF-IN-06')", async () => {
    const stream = sseStream();
    const ready = { status: "ready", quick_confirm: true } as const;
    route({
      list: (req) =>
        new URL(req.url).searchParams.has("cursor")
          ? page([doc(ID_B, { status: "read" })])
          : page([doc(ID_A)], "c1"),
      events: () => stream.response,
      other: () =>
        new Response(JSON.stringify(doc(ID_B, ready)), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    });
    const store = useDocumentsStore();
    await store.load();
    await store.loadMore();
    void store.connect();
    stream.send("document", {
      id: ID_B,
      status: "ready",
      kind: "factura",
      discarded_as: null,
      failure: null,
    });
    await vi.waitFor(() => expect(store.items.at(-1)?.quick_confirm).toBe(true));
    expect(store.items.map((d) => d.id)).toEqual([ID_A, ID_B]);
    expect(calls("/api/documents")).toHaveLength(2);
    store.disconnect();
  });

  it("un document de un id que no está en el listado lo relee req('RF-IN-01')", async () => {
    const stream = sseStream();
    route({ list: () => page([doc(ID_A)]), events: () => stream.response });
    const store = useDocumentsStore();
    await store.load();
    void store.connect();
    stream.send("document", {
      id: ID_B,
      status: "uploaded",
      kind: null,
      discarded_as: null,
      failure: null,
    });
    await vi.waitFor(() => expect(calls("/api/documents")).toHaveLength(2));
    store.disconnect();
  });

  it("resync relee el listado req('RF-IN-06')", async () => {
    const stream = sseStream();
    let n = 0;
    route({
      list: () => page(n++ === 0 ? [doc(ID_A)] : [doc(ID_A), doc(ID_B)]),
      events: () => stream.response,
    });
    const store = useDocumentsStore();
    void store.connect();
    stream.send("ready");
    await vi.waitFor(() => expect(store.items).toHaveLength(1));
    stream.send("resync");
    await vi.waitFor(() => expect(store.items).toHaveLength(2));
    store.disconnect();
  });

  it("si el servidor cierra el flujo, reconecta y relee con el nuevo ready req('RF-IN-06')", async () => {
    const first = sseStream();
    const second = sseStream();
    const streams = [first, second];
    route({
      list: () => page([doc(ID_A)]),
      events: () => streams.shift()!.response,
    });
    const store = useDocumentsStore();
    void store.connect();
    first.send("ready");
    await vi.waitFor(() => expect(calls("/api/documents")).toHaveLength(1));
    first.close();
    await vi.waitFor(() => expect(calls("/api/documents/events")).toHaveLength(2));
    second.send("ready");
    await vi.waitFor(() => expect(calls("/api/documents")).toHaveLength(2));
    store.disconnect();
  });

  it("tras un fallo de red reconecta con espera creciente req('RF-IN-06')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    const ok = sseStream();
    let attempt = 0;
    route({
      list: () => page([]),
      events: () => (++attempt < 3 ? Promise.reject(new TypeError("red")) : ok.response),
    });
    const store = useDocumentsStore();
    void store.connect();
    await vi.advanceTimersByTimeAsync(0);
    expect(attempt).toBe(1);
    await vi.advanceTimersByTimeAsync(999);
    expect(attempt).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    await vi.advanceTimersByTimeAsync(0);
    expect(attempt).toBe(2);
    // El segundo intento espera el doble.
    await vi.advanceTimersByTimeAsync(1999);
    expect(attempt).toBe(2);
    await vi.advanceTimersByTimeAsync(1);
    await vi.advanceTimersByTimeAsync(0);
    expect(attempt).toBe(3);
    ok.send("ready");
    await vi.advanceTimersByTimeAsync(0);
    expect(store.connected).toBe(true);
    store.disconnect();
  });

  it("disconnect corta el flujo y no reconecta req('RF-IN-06')", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    route({ list: () => page([]), events: () => Promise.reject(new TypeError("red")) });
    const store = useDocumentsStore();
    void store.connect();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls("/api/documents/events")).toHaveLength(1);
    store.disconnect();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(calls("/api/documents/events")).toHaveLength(1);
  });

  it("un 401 en el flujo cierra la sesión y no reintenta req('RF-AC-03')", async () => {
    route({
      list: () => page([]),
      events: () =>
        new Response(JSON.stringify({ type: PROBLEM.notAuthenticated }), {
          status: 401,
          headers: { "content-type": "application/problem+json" },
        }),
    });
    const session = useSessionStore();
    session.user = testUser({ user_id: "u" });
    const store = useDocumentsStore();
    await store.connect();
    expect(session.user).toBeNull();
    expect(calls("/api/documents/events")).toHaveLength(1);
  });

  it("filtro por estado y paginación con cursor req('RF-IN-06')", async () => {
    route({
      list: (req) => {
        const q = new URL(req.url).searchParams;
        if (q.get("cursor") === "c1") return page([doc(ID_B)]);
        return page([doc(ID_A)], "c1");
      },
      events: () => sseStream().response,
    });
    const store = useDocumentsStore();
    await store.setFilter({ status: ["needs_review"] });
    expect(
      new URL((calls("/api/documents")[0]![0] as Request).url).searchParams.getAll("status"),
    ).toEqual(["needs_review"]);
    expect(store.nextCursor).toBe("c1");
    await store.loadMore();
    expect(store.items.map((d) => d.id)).toEqual([ID_A, ID_B]);
    expect(store.nextCursor).toBeNull();
    const last = calls("/api/documents").at(-1)![0] as Request;
    expect(new URL(last.url).searchParams.getAll("status")).toEqual(["needs_review"]);
  });

  it("un cambio de filtro descarta la respuesta vieja que llega tarde req('RF-IN-06')", async () => {
    let release!: (r: Response) => void;
    const slow = new Promise<Response>((r) => (release = r));
    let n = 0;
    route({
      list: () => (n++ === 0 ? slow : page([doc(ID_B, { status: "approved" })])),
      events: () => sseStream().response,
    });
    const store = useDocumentsStore();
    const first = store.load();
    await store.setFilter({ status: ["approved"] });
    release(page([doc(ID_A)]));
    await first;
    expect(store.items.map((d) => d.id)).toEqual([ID_B]);
  });

  it("un documento que sale del filtro se quita del listado req('RF-IN-06')", async () => {
    route({ list: () => page([doc(ID_A)]), events: () => sseStream().response });
    const store = useDocumentsStore();
    await store.setFilter({ status: ["needs_review"] });
    const stream = sseStream();
    route({ list: () => page([doc(ID_A)]), events: () => stream.response });
    void store.connect();
    stream.send("document", {
      id: ID_A,
      status: "approved",
      kind: "factura",
      discarded_as: null,
      failure: null,
    });
    await vi.waitFor(() => expect(store.items).toHaveLength(0));
    store.disconnect();
  });

  it("aprobar con 409 devuelve los motivos y el reintento con acknowledged aprueba req('RF-IN-05') req('RF-IN-08')", async () => {
    const reason = {
      code: "total_no_cuadra",
      severity: "needs_acknowledgment",
      detail: "El total no cuadra.",
      field: "total",
      printed: "121.00",
      expected: "120.00",
      difference: "1.00",
    };
    const bodies: unknown[] = [];
    route({
      list: () => page([doc(ID_A)]),
      events: () => sseStream().response,
      other: async (req) => {
        const body = await req.json();
        bodies.push(body);
        if (bodies.length === 1) {
          return new Response(
            JSON.stringify({
              type: PROBLEM.approvalBlocked,
              title: "x",
              status: 409,
              pending_reasons: [reason],
            }),
            { status: 409, headers: { "content-type": "application/problem+json" } },
          );
        }
        return new Response(JSON.stringify({ ...doc(ID_A, { status: "approved" }) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      },
    });
    const store = useDocumentsStore();
    await store.load();

    const blocked = await store.approve(ID_A);
    expect(blocked.ok).toBe(false);
    if (!blocked.ok)
      expect(blocked.pendingReasons).toEqual([
        { code: reason.code, severity: reason.severity, field: reason.field },
      ]);
    expect(store.items[0]!.status).toBe("needs_review");

    const customer = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
    const done = await store.approve(ID_A, {
      acknowledged: ["total_no_cuadra"],
      customer_id: customer,
    });
    expect(done.ok).toBe(true);
    expect(bodies[1]).toEqual({
      acknowledged: ["total_no_cuadra"],
      customer_id: customer,
    });
    expect(store.items[0]!.status).toBe("approved");
  });

  it("al cerrar la sesión se vacía el store y se corta el flujo req('RF-AC-03')", async () => {
    const stream = sseStream();
    route({ list: () => page([doc(ID_A)]), events: () => stream.response });
    const session = useSessionStore();
    session.user = testUser({ user_id: "u" });
    const store = useDocumentsStore();
    void store.connect();
    stream.send("ready");
    await vi.waitFor(() => expect(store.items).toHaveLength(1));

    session.clear();
    await nextTick();
    expect(store.items).toEqual([]);
    expect(store.loaded).toBe(false);
    expect(store.connected).toBe(false);
    const signal = (fetchMock.mock.calls[0]![0] as Request).signal;
    expect(signal.aborted).toBe(true);
  });

  it("sin red el listado muestra el problema offline req('RF-IN-06')", async () => {
    route({ list: () => Promise.reject(new TypeError("red")), events: () => sseStream().response });
    const store = useDocumentsStore();
    await store.load();
    expect(store.problem).toBe("offline");
    expect(store.loading).toBe(false);
  });

  it("el lote y los fallos de IA salen de todos los estados, no del filtro activo req('RF-IN-01')", async () => {
    const stream = sseStream();
    route({
      list: (req) => {
        const statuses = new URL(req.url).searchParams.getAll("status");
        if (statuses.join() === "uploaded,read") return page([doc(ID_A, { status: "uploaded" })]);
        if (statuses.join() === "failed") {
          return page([
            doc(ID_B, { status: "failed", failure: "ai_limit_reached", failure_retriable: true }),
          ]);
        }
        return page([]);
      },
      events: () => stream.response,
    });
    const store = useDocumentsStore();
    await store.setFilter({ status: ["needs_review", "ready"] });
    await store.syncBatch();

    expect(store.items).toHaveLength(0);
    expect(store.batch).toEqual({ [ID_A]: { status: "uploaded", failure: null } });
    expect(store.aiFailures).toEqual({ [ID_B]: { failure: "ai_limit_reached", retriable: true } });

    void store.connect();
    stream.send("document", {
      id: ID_A,
      status: "needs_review",
      kind: "factura",
      discarded_as: null,
      failure: null,
    });
    await vi.waitFor(() => expect(store.batch[ID_A]?.status).toBe("needs_review"));
    store.disconnect();
  });

  it("el lote y los avisos recorren todas las páginas de la lista req('RF-IN-01')", async () => {
    const stream = sseStream();
    route({
      list: (req) => {
        const url = new URL(req.url);
        const statuses = url.searchParams.getAll("status").join();
        const cursor = url.searchParams.get("cursor");
        if (statuses === "failed" && !cursor) {
          return page([doc(ID_A, { status: "failed", failure: "ai_unavailable" })], "p2");
        }
        if (statuses === "failed" && cursor === "p2") {
          return page(
            [doc(ID_B, { status: "failed", failure: "ai_limit_reached", failure_retriable: true })],
            null,
          );
        }
        if (statuses === "uploaded,read" && !cursor) {
          return page([doc(ID_A, { status: "uploaded" })], "q2");
        }
        if (statuses === "uploaded,read" && cursor === "q2") {
          return page([doc(ID_B, { status: "read" })]);
        }
        return page([]);
      },
      events: () => stream.response,
    });
    const store = useDocumentsStore();
    await store.syncBatch();

    expect(Object.keys(store.batch).sort()).toEqual([ID_A, ID_B].sort());
    expect(Object.keys(store.aiFailures).sort()).toEqual([ID_A, ID_B].sort());
  });

  it("un cursor que nunca acaba se corta en un tope de páginas req('RF-IN-01')", async () => {
    route({
      list: () => page([doc(ID_A, { status: "uploaded" })], "siempre"),
      events: () => sseStream().response,
    });
    const r = await listAllDocuments(["uploaded"]);
    expect(r.ok && r.data.truncated).toBe(true);
    expect(calls("/api/documents")).toHaveLength(10);
  });

  it("un lote nuevo descarta el anterior si ya había terminado req('RF-IN-01')", () => {
    const store = useDocumentsStore();
    store.trackBatch([ID_A]);
    store.trackBatch([ID_B]);
    expect(Object.keys(store.batch)).toEqual([ID_A, ID_B]);

    store.batch[ID_A]!.status = "needs_review";
    store.batch[ID_B]!.status = "discarded";
    store.trackBatch(["cccccccc-cccc-4ccc-8ccc-cccccccccccc"]);
    expect(Object.keys(store.batch)).toEqual(["cccccccc-cccc-4ccc-8ccc-cccccccccccc"]);
  });

  it("una acción con suscripcion-inactiva pasa el store a solo lectura req('RN-12')", async () => {
    route({
      list: () => page([]),
      events: () => sseStream().response,
      other: () =>
        new Response(
          JSON.stringify({ type: PROBLEM.subscriptionInactive, title: "x", status: 403 }),
          { status: 403, headers: { "content-type": "application/problem+json" } },
        ),
    });
    const store = useDocumentsStore();
    expect(store.readOnly).toBe(false);

    const r = await store.approve(ID_A, {});

    expect(r.ok).toBe(false);
    expect(store.readOnly).toBe(true);
    store.reset();
    expect(store.readOnly).toBe(false);
  });
});
