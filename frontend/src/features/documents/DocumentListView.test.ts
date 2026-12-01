import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({
  listDocuments: vi.fn(),
  listAllDocuments: vi.fn(),
  uploadDocuments: vi.fn(),
  retryDocument: vi.fn(),
  openDocumentEvents: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import DocumentListView from "./DocumentListView.vue";
import { useDocumentsStore } from "@/stores/documents";
import type { DocumentStatus, DocumentSummary } from "./api";
import { summary } from "./testing";

const enc = new TextEncoder();
let wrapper: VueWrapper | null = null;
let backend: DocumentSummary[] = [];
let send: (event: string, data?: unknown) => void;

/** Servidor falso: filtra por `status` como la API real, sea cual sea el filtro de la pantalla. */
function fakeList({ status }: { status?: DocumentStatus[] } = {}) {
  const items = backend.filter((d) => !status?.length || status.includes(d.status));
  return Promise.resolve({ ok: true, data: { items, next_cursor: null } });
}

async function mountList() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "documents", component: DocumentListView },
      { path: "/documentos/:id", name: "document-review", component: { template: "<div />" } },
    ],
  });
  await router.push("/");
  wrapper = mount(DocumentListView, { global: { plugins: [router] } });
  await flushPromises();
  return wrapper;
}

const STATUS_REGION = '[role="status"][aria-atomic="true"]';

/** Cambia el estado de un documento en el servidor falso y emite su evento SSE. */
async function progress(
  id: string,
  status: DocumentStatus,
  failure: DocumentSummary["failure"] = null,
) {
  backend = backend.map((d) => (d.id === id ? { ...d, status, failure } : d));
  send("document", { id, status, kind: "factura", discarded_as: null, failure });
  await vi.waitFor(() => {
    expect(useDocumentsStore().batch[id]?.status).toBe(status);
  });
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  backend = [];
  api.listDocuments.mockImplementation(fakeList);
  api.listAllDocuments.mockImplementation(async (status: DocumentStatus[]) => {
    const r = await fakeList({ status });
    return { ok: true, data: { items: r.data.items, truncated: false } };
  });
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  send = (event, data = {}) =>
    controller.enqueue(enc.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
  api.openDocumentEvents.mockResolvedValue({ ok: true, data: body });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("DocumentListView: lote con el filtro por defecto", () => {
  it("la barra de progreso sale aunque «Para revisar» no traiga los documentos en proceso req('RF-IN-01')", async () => {
    backend = [
      summary("A", { status: "uploaded", kind: null }),
      summary("B", { status: "read", kind: null }),
      summary("C", { status: "needs_review" }),
    ];
    const w = await mountList();

    // La lista visible solo trae el documento para revisar...
    expect(w.findAll("ul[aria-label] li")).toHaveLength(1);
    // ...pero el lote incluye los dos que se están leyendo.
    expect(w.get('[data-testid="batch-progress"]').text()).toContain("Leyendo 0 de 2 documentos");
    expect(w.get('[role="progressbar"]').attributes("aria-valuemax")).toBe("2");
  });

  it("«Terminado» se anuncia al acabar todo el lote, con sus descartados y fallidos req('RF-IN-01')", async () => {
    backend = [
      summary("A", { status: "uploaded", kind: null }),
      summary("B", { status: "read", kind: null }),
      summary("D", { status: "uploaded", kind: null }),
    ];
    const w = await mountList();
    expect(w.get('[data-testid="batch-progress"]').text()).toContain("0 de 3");

    await progress("A", "needs_review");
    expect(w.get('[data-testid="batch-progress"]').text()).toContain("Leyendo 1 de 3");
    // Con uno terminado todavía no hay anuncio de fin.
    expect(w.get(STATUS_REGION).text()).not.toContain("Terminado");

    await progress("B", "discarded");
    await progress("D", "failed", "internal");

    expect(w.find('[data-testid="batch-progress"]').exists()).toBe(false);
    expect(w.get(STATUS_REGION).text()).toBe(
      "Terminado: 1 para revisar, 1 no importados, 1 con problemas.",
    );
    expect(w.text()).toContain("Revisar el primero");
  });
});

describe("DocumentListView: avisos de IA con el filtro por defecto", () => {
  it("«IA no disponible» se ve sin ir a «Con problemas» y permite reintentar req('RF-IN-01')", async () => {
    backend = [
      summary("F1", {
        status: "failed",
        failure: "ai_unavailable",
        failure_retriable: true,
        kind: null,
      }),
      summary("F2", { status: "failed", failure: "internal", failure_retriable: false }),
    ];
    api.retryDocument.mockResolvedValue({
      ok: true,
      data: { ...summary("F1", { status: "uploaded", kind: null }), review_reasons: [] },
    });
    const w = await mountList();

    expect(w.text()).toContain("La IA no está disponible ahora mismo");
    const retry = w.findAll("button").find((b) => b.text() === "Reintentar los pendientes");
    await retry!.trigger("click");
    await flushPromises();

    // Solo el fallo de IA es reintentable; el interno no.
    expect(api.retryDocument).toHaveBeenCalledTimes(1);
    expect(api.retryDocument).toHaveBeenCalledWith("F1");
  });

  it("«límite agotado» manda sobre «no disponible» req('RF-IN-01')", async () => {
    backend = [
      summary("F1", { status: "failed", failure: "ai_limit_reached", failure_retriable: true }),
      summary("F2", { status: "failed", failure: "ai_unavailable", failure_retriable: true }),
    ];
    const w = await mountList();

    expect(w.text()).toContain("Has usado todo el límite de IA de este mes");
    expect(w.text()).not.toContain("La IA no está disponible ahora mismo");
  });

  it("un fallo de IA que llega por SSE enciende el aviso y uno resuelto lo apaga req('RF-IN-01')", async () => {
    backend = [summary("C", { status: "needs_review" })];
    const w = await mountList();
    expect(w.text()).not.toContain("La IA no está disponible");

    backend = [
      summary("C", { status: "needs_review" }),
      summary("N", { status: "failed", failure: "ai_unavailable", failure_retriable: true }),
    ];
    send("document", {
      id: "N",
      status: "failed",
      kind: null,
      discarded_as: null,
      failure: "ai_unavailable",
    });
    await vi.waitFor(() => expect(w.text()).toContain("La IA no está disponible ahora mismo"));

    send("document", {
      id: "N",
      status: "uploaded",
      kind: null,
      discarded_as: null,
      failure: null,
    });
    await vi.waitFor(() => expect(w.text()).not.toContain("La IA no está disponible ahora mismo"));
  });
});

describe("DocumentListView: subida y solo lectura", () => {
  async function pick(w: VueWrapper, names: string[]) {
    const input = w.get('[data-testid="file-input"]');
    const files = names.map((n) => new File(["%PDF"], n, { type: "application/pdf" }));
    Object.defineProperty(input.element, "files", { value: files, configurable: true });
    await input.trigger("change");
    await flushPromises();
  }

  it("lo recién subido forma el lote y se sigue desde el principio req('RF-IN-01')", async () => {
    const w = await mountList();
    api.uploadDocuments.mockResolvedValue({
      ok: true,
      data: {
        items: [
          {
            outcome: "imported",
            filename: "a.pdf",
            document: summary("N1", { status: "uploaded", kind: null }),
          },
        ],
      },
    });

    await pick(w, ["a.pdf"]);

    expect(w.get('[data-testid="batch-progress"]').text()).toContain("Leyendo 0 de 1");
  });

  it("sin suscripción activa no se muestra la zona de subida req('RN-12')", async () => {
    const w = await mountList();
    api.uploadDocuments.mockResolvedValue({
      ok: false,
      status: 403,
      type: PROBLEM.subscriptionInactive,
    });

    await pick(w, ["a.pdf"]);

    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(w.find('[data-testid="file-input"]').exists()).toBe(false);
    expect(useDocumentsStore().readOnly).toBe(true);
  });

  it("el solo lectura que descubre otra pantalla también se ve aquí req('RN-12')", async () => {
    useDocumentsStore().readOnly = true;
    const w = await mountList();

    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(w.find('[data-testid="file-input"]').exists()).toBe(false);
  });
});
