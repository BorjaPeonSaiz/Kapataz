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
  getDocument: vi.fn(),
  approveDocument: vi.fn(),
  excludeDocument: vi.fn(),
  reopenDocument: vi.fn(),
  uploadPhotos: vi.fn(),
  getPhotoNotice: vi.fn(),
  openDocumentEvents: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import DocumentListView from "./DocumentListView.vue";
import { useDocumentsStore } from "@/stores/documents";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useSessionStore } from "@/stores/session";
import { PENDING_NOTICE, testUser } from "@/test/user";
import type { DocumentFilter, DocumentStatus, DocumentSummary } from "./api";
import { card, detail, summary } from "./testing";

const enc = new TextEncoder();
let wrapper: VueWrapper | null = null;
let backend: DocumentSummary[] = [];
let send: (event: string, data?: unknown) => void;

/** Servidor falso: filtra por `status` como la API real, sea cual sea el filtro de la pantalla. */
function fakeList({ status, kind }: DocumentFilter = {}) {
  const items = backend.filter(
    (d) =>
      (!status?.length || status.includes(d.status)) &&
      (!kind?.length || (d.kind !== null && kind.includes(d.kind))),
  );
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
  wrapper = mount(DocumentListView, { global: { plugins: [router] }, attachTo: document.body });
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
  api.getDocument.mockImplementation((id: string) =>
    Promise.resolve({ ok: true, data: detail(backend.find((d) => d.id === id)) }),
  );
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

describe("DocumentListView: filtro al entrar", () => {
  const pressed = (w: VueWrapper) =>
    w.findAll("button[aria-pressed=true]").map((button) => button.text());
  /** Las lecturas del listado se quedan en el aire hasta que la prueba las suelta, en orden. */
  function holdLists() {
    const held: (() => void)[] = [];
    api.listDocuments.mockImplementation(
      (filter: DocumentFilter) =>
        new Promise((resolve) => held.push(() => resolve(fakeList(filter)))),
    );
    return async () => {
      held.shift()!();
      await flushPromises();
    };
  }

  it("si el flujo relee la lista durante la primera carga, sigue en «Para revisar» req('RF-IN-06')", async () => {
    backend = [summary("A", { status: "needs_review" }), summary("B", { status: "approved" })];
    const release = holdLists();
    const w = await mountList();
    send("ready");
    await vi.waitFor(() => expect(api.listDocuments).toHaveBeenCalledTimes(2));
    await release();
    await release();

    expect(api.listDocuments).toHaveBeenCalledTimes(2);
    expect(pressed(w)).toEqual(["Para revisar"]);
    expect(w.find('[data-row="A"]').exists()).toBe(true);
  });

  it("sin nada para revisar pasa a «Aprobados» aunque el flujo relea la lista req('RF-IN-06')", async () => {
    backend = [summary("B", { status: "approved" })];
    const release = holdLists();
    const w = await mountList();
    send("ready");
    await vi.waitFor(() => expect(api.listDocuments).toHaveBeenCalledTimes(2));
    await release();
    await release();
    await release();

    expect(pressed(w)).toEqual(["Aprobados"]);
    expect(w.find('[data-row="B"]').exists()).toBe(true);
  });

  it("el filtro elegido durante la primera carga no se cambia solo req('RF-IN-06')", async () => {
    backend = [summary("B", { status: "approved" })];
    const release = holdLists();
    const w = await mountList();
    await w
      .findAll("button")
      .find((button) => button.text() === "Con problemas")!
      .trigger("click");
    await release();
    await release();

    expect(api.listDocuments).toHaveBeenCalledTimes(2);
    expect(pressed(w)).toEqual(["Con problemas"]);
  });

  it("tras elegir un filtro, el foco va a los resultados solo si no está ya en otro control req('RNF-10')", async () => {
    backend = [summary("A", { status: "needs_review" })];
    const w = await mountList();
    const release = holdLists();
    const filter = (name: string) => w.findAll("button").find((b) => b.text() === name)!;
    const choose = async (name: string) => {
      (filter(name).element as HTMLElement).focus();
      await filter(name).trigger("click");
    };

    await choose("Con problemas");
    await release();
    expect(document.activeElement?.tagName).toBe("H2");

    await choose("Aprobados");
    (filter("Compras").element as HTMLElement).focus();
    await release();
    expect(document.activeElement).toBe(filter("Compras").element);
  });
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

  it("sin aceptar el aviso de IA no se reintenta nada req('RNF-01')", async () => {
    backend = [
      summary("F1", { status: "failed", failure: "ai_unavailable", failure_retriable: true }),
    ];
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    const w = await mountList();
    await w
      .findAll("button")
      .find((b) => b.text() === "Reintentar los pendientes")!
      .trigger("click");
    const notice = useAiNoticeStore();
    expect(notice.asking).toBe(true);
    await notice.decline();
    await flushPromises();
    expect(api.retryDocument).not.toHaveBeenCalled();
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

describe("DocumentListView: confirmar desde la tarjeta", () => {
  const ready = (id: string, over: Partial<DocumentSummary> = {}) =>
    summary(id, { status: "ready", kind: "factura_proveedor", quick_confirm: true, card, ...over });
  /** El servidor cambia el estado del documento y devuelve su detalle. */
  const becomes = (status: DocumentStatus) => async (id: string) => {
    backend = backend.map((d) => (d.id === id ? { ...d, status, quick_confirm: false } : d));
    return { ok: true, data: detail({ ...backend.find((d) => d.id === id)! }) };
  };
  const rowOf = (id: string) => wrapper!.get(`[data-row="${id}"]`);
  async function press(id: string, text: string) {
    await rowOf(id)
      .findAll("button")
      .find((b) => b.text() === text)!
      .trigger("click");
    await flushPromises();
  }

  it("confirma los datos enseñados y la fila se queda en su sitio, con «Deshacer» req('RF-IN-06')", async () => {
    const at = (day: number) => `2026-11-${day}T10:00:00Z`;
    backend = [
      ready("A", { uploaded_at: at(25) }),
      ready("B", { uploaded_at: at(24) }),
      ready("C", { uploaded_at: at(23) }),
    ];
    api.approveDocument.mockImplementation(becomes("approved"));
    api.excludeDocument.mockImplementation(becomes("excluded"));
    api.reopenDocument.mockImplementation(becomes("ready"));
    const w = await mountList();
    await press("B", "Confirmar");

    expect(api.approveDocument).toHaveBeenCalledWith("B", {
      quick_extraction_id: card.extraction_id,
    });
    const order = () => w.findAll("[data-row]").map((r) => r.attributes("data-row"));
    expect(order()).toEqual(["A", "B", "C"]);
    expect(rowOf("B").text()).toContain("Confirmado");
    expect(document.activeElement?.textContent?.trim()).toBe("Deshacer");
    expect(w.get(STATUS_REGION).text()).toBe("B.pdf: confirmado.");

    // Una relectura del listado no se la lleva.
    await useDocumentsStore().load();
    await flushPromises();
    expect(order()).toEqual(["A", "B", "C"]);

    await press("B", "Deshacer");
    expect(api.excludeDocument).toHaveBeenCalledWith("B");
    expect(rowOf("B").text()).toContain("Excluido");
    await press("B", "Volver a revisar");
    expect(api.reopenDocument).toHaveBeenCalledWith("B");
    // Vuelve a estar para confirmar y el foco sigue en su fila.
    expect(rowOf("B").element.contains(document.activeElement)).toBe(true);
  });

  it("si cambió en otra pestaña, se relee y solo queda «Revisar» req('RF-IN-06')", async () => {
    backend = [ready("A")];
    api.approveDocument.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.quickConfirmNotAllowed,
    });
    api.getDocument.mockResolvedValue({
      ok: true,
      data: detail({ ...ready("A"), card: { ...card, total: "999.00" } }),
    });
    await mountList();
    await press("A", "Confirmar");

    expect(rowOf("A").text()).toContain("999,00");
    expect(rowOf("A").findAll("button")).toHaveLength(0);
    expect(rowOf("A").get("a").text()).toBe("Revisar");
  });

  it("sin red la fila lo dice y se puede repetir req('RF-IN-06')", async () => {
    backend = [ready("A")];
    api.approveDocument.mockRejectedValueOnce(new TypeError("fetch failed"));
    api.approveDocument.mockImplementationOnce(becomes("approved"));
    await mountList();
    await press("A", "Confirmar");
    expect(rowOf("A").get('[role="alert"]').text()).toContain("No se ha guardado nada");
    await press("A", "Confirmar");
    expect(rowOf("A").text()).toContain("Confirmado");
  });

  it("«Compras» trae los de proveedor en cualquier estado req('RF-CM-01')", async () => {
    backend = [
      ready("A"),
      ready("B", { status: "approved", quick_confirm: false }),
      summary("C", { status: "approved", kind: "factura" }),
    ];
    const w = await mountList();
    await w
      .findAll("button")
      .find((b) => b.text() === "Compras")!
      .trigger("click");
    await flushPromises();
    expect(w.findAll("[data-row]").map((r) => r.attributes("data-row"))).toEqual(["A", "B"]);
    // Uno de proveedor que cambia de estado sigue en el filtro, y se relee para tener su resumen.
    const read = { status: "needs_review", card: { ...card, total: "999.00" } } as const;
    backend = backend.map((d) => (d.id === "A" ? { ...d, ...read } : d));
    api.listDocuments.mockClear();
    send("document", {
      id: "A",
      status: "needs_review",
      kind: "factura_proveedor",
      discarded_as: null,
      failure: null,
    });
    await vi.waitFor(() => expect(rowOf("A").text()).toContain("Para revisar"));
    await vi.waitFor(() => expect(rowOf("A").text()).toContain("999,00"));
    expect(api.listDocuments).not.toHaveBeenCalled();
  });
});

describe("DocumentListView: fotos hechas en otra pantalla", () => {
  it("al entrar abre su hoja, y solo una vez req('RF-IN-01')", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:x");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    api.getPhotoNotice.mockResolvedValue({ ok: true, data: { pending: false } });
    useDocumentsStore().handOverPhotos([new File(["x"], "a.jpg", { type: "image/jpeg" })]);
    const w = await mountList();
    expect(w.get('[role="dialog"]').text()).toContain("Fotos de este documento");
    // Sin nada para revisar se pasa a «Aprobados», pero el foco no sale de la hoja.
    expect(w.get('[role="dialog"]').element.contains(document.activeElement)).toBe(true);
    w.unmount();
    const again = await mountList();
    expect(again.find('[role="dialog"]').exists()).toBe(false);
    vi.restoreAllMocks();
  });
});

describe("DocumentListView: las fotos son de quien las hizo", () => {
  const photo = () => [new File(["x"], "a.jpg", { type: "image/jpeg" })];
  beforeEach(() => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:x");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    api.getPhotoNotice.mockResolvedValue({ ok: true, data: { pending: false } });
  });
  afterEach(() => vi.restoreAllMocks());

  it("no pasan a la cuenta que entra después, aunque se hicieran sin sesión req('RN-10')", async () => {
    const session = useSessionStore();
    const store = useDocumentsStore();
    store.handOverPhotos(photo());
    session.user = testUser({ user_id: "berta" });
    await flushPromises();
    expect(store.takePhotos()).toEqual([]);

    store.handOverPhotos(photo());
    session.user = testUser({ user_id: "carla" });
    await flushPromises();
    expect(store.takePhotos()).toEqual([]);
  });

  it("al perder la sesión la hoja se cierra y no vuelve a abrirse sola req('RN-10')", async () => {
    const session = useSessionStore();
    session.user = testUser();
    useDocumentsStore().handOverPhotos(photo());
    const w = await mountList();
    expect(w.find('[role="dialog"]').exists()).toBe(true);
    session.user = null;
    await flushPromises();
    expect(w.find('[role="dialog"]').exists()).toBe(false);
    // La zona de subida se vuelve a montar al pasar por solo lectura.
    const store = useDocumentsStore();
    store.readOnly = true;
    await flushPromises();
    store.readOnly = false;
    await flushPromises();
    expect(w.find('[role="dialog"]').exists()).toBe(false);
  });
});

describe("DocumentListView: sin resumen", () => {
  it("no se confirma lo que no se ha enseñado req('RF-IN-06')", async () => {
    backend = [summary("A", { status: "ready", quick_confirm: true, card: null })];
    const w = await mountList();
    await w.get('[data-row="A"] button').trigger("click");
    await flushPromises();
    expect(api.approveDocument).not.toHaveBeenCalled();
    expect(w.findAll('[data-row="A"] button')).toHaveLength(0);
  });
});

describe("DocumentListView: vacío y sin conexión (docs/11 §13.1)", () => {
  it("un filtro sin nada deja quitarlo req('RNF-10')", async () => {
    backend = [summary("A", { status: "needs_review" })];
    const w = await mountList();
    await w
      .findAll("button")
      .find((b) => b.text().startsWith("Con problemas"))!
      .trigger("click");
    await flushPromises();
    await w
      .findAll("button")
      .find((b) => b.text() === "Quitar el filtro")!
      .trigger("click");
    await flushPromises();
    expect(w.findAll("ul[aria-label] li")).toHaveLength(1);
  });

  it("sin conexión sale un solo aviso, y no dice que no haya documentos req('RNF-08')", async () => {
    api.listDocuments.mockRejectedValue(new TypeError("red"));
    const w = await mountList();
    expect(w.text().match(/Sin conexión|No hay conexión/g)).toHaveLength(1);
    expect(w.text()).not.toContain("Quitar el filtro");
  });

  it("si falla al cambiar de filtro, no deja los del anterior req('RNF-08')", async () => {
    backend = [summary("A", { status: "needs_review" })];
    const w = await mountList();
    api.listDocuments.mockResolvedValue({ ok: false, status: 500 });
    await w
      .findAll("button")
      .find((b) => b.text().startsWith("Con problemas"))!
      .trigger("click");
    await flushPromises();
    expect(w.findAll("ul[aria-label] li")).toHaveLength(0);
    expect(w.text()).toContain("Volver a intentarlo");
  });
});
