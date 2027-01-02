import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({
  getDocument: vi.fn(),
  getDocumentFile: vi.fn(),
  getCustomerCandidates: vi.fn(),
  getSupplierCandidates: vi.fn(),
  correctExtraction: vi.fn(),
  approveDocument: vi.fn(),
  excludeDocument: vi.fn(),
  reopenDocument: vi.fn(),
  retryDocument: vi.fn(),
  reclassifyDocument: vi.fn(),
  listDocuments: vi.fn(),
  openDocumentEvents: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import DocumentReviewView from "./DocumentReviewView.vue";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { useDocumentsStore } from "@/stores/documents";
import { useSessionStore } from "@/stores/session";
import { PENDING_NOTICE, testUser } from "@/test/user";
import { detail, DOC_ID, reason } from "./testing";
import type { DocumentDetail } from "./api";

const OTHER_ID = "d2222222-2222-4222-8222-222222222222";
const SUPPLIER = {
  id: "5a111111-1111-4111-8111-111111111111",
  name: "Suministros Pérez",
  tax_id: null,
  address: null,
};
let w: VueWrapper;
const stub = { template: "<div />" };

async function open(doc: DocumentDetail, query = "") {
  api.getDocument.mockResolvedValue({ ok: true, data: doc });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/documentos", name: "documents", component: stub },
      { path: "/documentos/:id", name: "document-review", component: DocumentReviewView },
      { path: "/compras", name: "purchases", component: stub },
      { path: "/mis-datos", name: "profile", component: stub },
    ],
  });
  await router.push(`/documentos/${DOC_ID}${query}`);
  w = mount(
    { components: { RouterView }, template: "<RouterView />" },
    { global: { plugins: [router] }, attachTo: document.body },
  );
  await flushPromises();
  return router;
}
async function press(text: string) {
  const b = w.findAll("button").find((x) => x.text() === text);
  if (!b) throw new Error(`No hay botón «${text}»`);
  await b.trigger("click");
  await flushPromises();
}
const kindSelect = () => w.get('[data-field="kind"] select');
const kindValue = () => (kindSelect().element as HTMLSelectElement).value;

/** El detalle con su clase, también en la extracción. */
function of(kind: "factura" | "factura_proveedor", over: Partial<DocumentDetail> = {}) {
  const base = detail();
  return detail({ kind, extraction: { ...base.extraction!, kind }, ...over });
}
const doubtful = (over: Partial<DocumentDetail> = {}) =>
  of("factura", {
    issuer_doubt: "issuer_is_not_professional",
    review_reasons: [
      reason({ code: "emisor_dudoso", severity: "blocking", field: null, printed: null }),
    ],
    ...over,
  });

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.getDocumentFile.mockResolvedValue({ ok: false, status: 404 });
  const none = { ok: true, data: { same_tax_id: null, similar: [] } };
  api.getCustomerCandidates.mockResolvedValue(none);
  api.getSupplierCandidates.mockResolvedValue(none);
  api.listDocuments.mockResolvedValue({ ok: true, data: { items: [], next_cursor: null } });
  api.openDocumentEvents.mockReturnValue(new Promise(() => undefined));
});
afterEach(() => w.unmount());

describe("revisión: qué es el documento", () => {
  it("con el emisor dudoso no hay clase elegida y «Elegir qué es» lleva a ella req('RN-14')", async () => {
    await open(doubtful());
    expect(kindValue()).toBe("");
    expect(w.text()).toContain("Elige qué es antes de confirmarlo");
    expect(w.text()).not.toContain("Añade tu NIF en Mis datos");
    await press("Elegir qué es");
    expect(document.activeElement).toBe(kindSelect().element);
  });

  it("mientras no se elige, no da por cierta la clase leída req('RN-14')", async () => {
    await open(
      of("factura_proveedor", {
        issuer_doubt: "no_professional_tax_id",
        review_reasons: [reason({ code: "emisor_dudoso", severity: "blocking", field: null })],
      }),
    );
    expect(w.get("header").text()).not.toContain("Factura de proveedor");
    expect(w.text()).not.toContain("Es una compra");
    expect(w.text()).not.toContain("se creará al aprobar");
    const legends = () => w.findAll("legend").map((l) => l.text());
    expect(legends()).toEqual(["Quién emite", "A nombre de"]);
    await kindSelect().setValue("factura_proveedor");
    expect(legends()).toEqual(["Proveedor", "A nombre de"]);
    expect(w.text()).toContain("Es una compra");
  });

  it("sin NIF en «Mis datos» el aviso lleva allí req('RN-14')", async () => {
    await open(doubtful({ issuer_doubt: "no_professional_tax_id" }));
    const link = w.findAll("a").find((a) => a.text().includes("Añade tu NIF en Mis datos"));
    expect(link?.attributes("href")).toContain("/mis-datos");
  });

  it("elegir la clase, aunque sea la leída, la manda al guardar req('RN-14')", async () => {
    await open(doubtful());
    api.correctExtraction.mockResolvedValue({ ok: true, data: of("factura") });
    await kindSelect().setValue("factura");
    await press("Guardar cambios");
    expect(api.correctExtraction.mock.calls[0]![1]).toMatchObject({ kind: "factura" });
    expect(kindValue()).toBe("factura");
    expect(w.text()).not.toContain("Elige qué es antes de confirmarlo");
  });

  it("corregir otro dato sin elegir la clase no la manda req('RN-14')", async () => {
    await open(doubtful());
    api.correctExtraction.mockResolvedValue({ ok: true, data: doubtful() });
    await w.get('[data-field="number"] input').setValue("F-2");
    await press("Guardar cambios");
    expect(api.correctExtraction.mock.calls[0]![1]).not.toHaveProperty("kind");
    expect(kindValue()).toBe("");
  });

  it("pasar de propio a proveedor cambia los campos y, al guardar, los candidatos req('RF-CM-02')", async () => {
    await open(of("factura"));
    expect(w.text()).toContain("Cliente nuevo: se creará al aprobar.");
    await kindSelect().setValue("factura_proveedor");
    const legends = () => w.findAll("legend").map((l) => l.text());
    expect(legends()).toEqual(["Proveedor", "A nombre de"]);
    // Hasta guardar, los candidatos son los del otro lado: no se enseñan.
    expect(w.text()).not.toContain("Cliente nuevo");

    api.correctExtraction.mockResolvedValue({ ok: true, data: of("factura_proveedor") });
    await press("Guardar cambios");
    expect(api.getSupplierCandidates).toHaveBeenCalledTimes(1);
    expect(w.text()).toContain("Proveedor nuevo: se creará al aprobar.");
    expect(w.text()).toContain("cuenta en lo que has comprado, no en lo que has facturado");
  });

  it("«Otro» lo excluye al guardar, sin corregir nada req('RF-IN-02')", async () => {
    await open(of("factura"));
    api.excludeDocument.mockResolvedValue({
      ok: true,
      data: of("factura", { status: "excluded" }),
    });
    await kindSelect().setValue("otro");
    expect(w.text()).toContain("quedará excluido");
    await press("Guardar cambios");
    expect(api.excludeDocument).toHaveBeenCalledWith(DOC_ID);
    expect(api.correctExtraction).not.toHaveBeenCalled();
  });

  it("un descartado se rescata con cualquiera de las cinco clases req('RF-IN-02') req('RF-CM-01')", async () => {
    await open(
      detail({ status: "discarded", kind: "otro", discarded_as: "desconocido", extraction: null }),
    );
    expect(w.findAll('[data-field="kind"] option:not([disabled])')).toHaveLength(5);
    await press("Leer otra vez");
    expect(api.reclassifyDocument).not.toHaveBeenCalled();
    api.reclassifyDocument.mockResolvedValue({
      ok: true,
      data: detail({ status: "read", kind: "factura_proveedor", extraction: null }),
    });
    await kindSelect().setValue("factura_proveedor");
    await press("Leer otra vez");
    expect(api.reclassifyDocument).toHaveBeenCalledWith(DOC_ID, "factura_proveedor");
  });

  it("sin aceptar el aviso de IA no se rescata ni se reintenta: vuelven a leerlo req('RNF-01')", async () => {
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    const notice = useAiNoticeStore();
    await open(
      detail({ status: "discarded", kind: "otro", discarded_as: "desconocido", extraction: null }),
    );
    await kindSelect().setValue("factura_proveedor");
    await press("Leer otra vez");
    expect(notice.asking).toBe(true);
    await notice.decline();
    await flushPromises();
    expect(api.reclassifyDocument).not.toHaveBeenCalled();

    w.unmount();
    await open(detail({ status: "failed", failure: "internal", failure_retriable: true }));
    await press("Reintentar");
    expect(notice.asking).toBe(true);
    await notice.decline();
    await flushPromises();
    expect(api.retryDocument).not.toHaveBeenCalled();
  });
});

describe("revisión: una compra", () => {
  it("se enlaza con el proveedor elegido, nunca con un cliente req('RF-CM-02') req('RN-14')", async () => {
    api.getSupplierCandidates.mockResolvedValue({
      ok: true,
      data: { same_tax_id: null, similar: [SUPPLIER] },
    });
    await open(of("factura_proveedor", { status: "ready" }));
    expect(api.getCustomerCandidates).not.toHaveBeenCalled();
    expect(w.text()).toContain("¿Es alguno de estos proveedores?");
    await w.get(`input[type="radio"][value="${SUPPLIER.id}"]`).setValue(true);
    api.approveDocument.mockResolvedValue({
      ok: true,
      data: of("factura_proveedor", { status: "approved", supplier: SUPPLIER }),
    });
    await press("Aprobar");
    expect(api.approveDocument).toHaveBeenCalledWith(DOC_ID, {
      acknowledged: [],
      supplier_id: SUPPLIER.id,
    });
    expect(w.text()).toContain("Aprobado. Ya está en tus compras.");
    expect(w.text()).toContain("Proveedor: Suministros Pérez");
    expect(w.get("header").text()).toContain("Compra");
    expect(w.text()).not.toContain("Del histórico");
  });

  it("si el elegido ya no existe, lo dice y deja elegir otra vez req('RF-CM-02')", async () => {
    api.getSupplierCandidates.mockResolvedValue({
      ok: true,
      data: { same_tax_id: null, similar: [SUPPLIER] },
    });
    await open(of("factura_proveedor", { status: "ready" }));
    await w.get(`input[type="radio"][value="${SUPPLIER.id}"]`).setValue(true);
    api.approveDocument.mockResolvedValue({
      ok: false,
      status: 422,
      type: PROBLEM.supplierNotFound,
    });
    api.getSupplierCandidates.mockResolvedValue({
      ok: true,
      data: { same_tax_id: null, similar: [] },
    });
    await press("Aprobar");
    expect(w.text()).toContain("El proveedor que habías elegido ya no existe");
    expect(w.find(`input[type="radio"][value="${SUPPLIER.id}"]`).exists()).toBe(false);
    await press("Aprobar");
    expect(api.approveDocument).toHaveBeenLastCalledWith(DOC_ID, {
      acknowledged: [],
      supplier_id: null,
    });
  });

  it("excluir una aprobada habla de compras, no del histórico req('RN-14')", async () => {
    await open(of("factura_proveedor", { status: "approved", supplier: SUPPLIER }));
    await press("Excluir");
    expect(w.get('[role="dialog"] h2').text()).toBe("Quitar de las compras");
  });

  it("la referencia del artículo solo se enseña en una compra req('RF-IN-06')", async () => {
    const lines = [{ concept: "Tubo", item_reference: "REF-7", amount: "10.00" }];
    const base = of("factura_proveedor");
    const extraction = { ...base.extraction!, values: { ...base.extraction!.values, lines } };
    await open({ ...base, extraction });
    const field = '[data-field="lines[0].item_reference"] input';
    expect((w.get(field).element as HTMLInputElement).value).toBe("REF-7");
    await kindSelect().setValue("factura");
    expect(w.find(field).exists()).toBe(false);
  });

  it("abierta desde Compras, vuelve a Compras req('RF-CM-01')", async () => {
    await open(of("factura_proveedor", { status: "approved" }), "?desde=compras");
    expect(w.get("main > a").attributes("href")).toBe("/compras");
    expect(w.get("main > a").text()).toContain("Compras");
  });

  it("y con los filtros que había req('RF-CM-01')", async () => {
    api.getDocument.mockResolvedValue({ ok: true, data: of("factura_proveedor") });
    const history = createMemoryHistory();
    const router = createRouter({
      history,
      routes: [
        { path: "/compras", name: "purchases", component: stub },
        { path: "/documentos", name: "documents", component: stub },
        { path: "/mis-datos", name: "profile", component: stub },
        { path: "/documentos/:id", name: "document-review", component: DocumentReviewView },
      ],
    });
    vi.spyOn(history, "state", "get").mockReturnValue({ back: "/compras?clase=offer" });
    await router.push(`/documentos/${DOC_ID}?desde=compras`);
    w = mount(DocumentReviewView, { global: { plugins: [router] } });
    await flushPromises();
    expect(w.get("main > a").attributes("href")).toBe("/compras?clase=offer");
    vi.restoreAllMocks();
  });
});

describe("revisión: posible duplicado", () => {
  it("dice con qué coincide y enlaza al otro req('RF-IN-05')", async () => {
    await open(
      of("factura_proveedor", {
        duplicate_of: OTHER_ID,
        review_reasons: [reason({ code: "posible_duplicado", field: null, printed: null })],
      }),
    );
    const notice = w.get('[data-reason="posible_duplicado"]');
    expect(notice.text()).toContain("Emisor SL, número F-1, del 01/11/2026.");
    expect(notice.get("a").attributes("href")).toBe(`/documentos/${OTHER_ID}`);
    expect(notice.text()).toContain("No es el mismo");
    expect(notice.findAll("button")).toHaveLength(0);
  });
});

describe("revisión: una foto que hay que repetir", () => {
  const failed = (failure: DocumentDetail["failure"]) =>
    detail({
      status: "failed",
      kind: null,
      origin: "photo",
      extraction: null,
      failure,
      failure_retriable: false,
    });

  it("explica qué hacer, sin reintento, y el foco va a «Hacer otra foto» req('RF-IN-10')", async () => {
    api.getDocumentFile.mockResolvedValue({
      ok: false,
      status: 404,
      type: PROBLEM.documentWithoutPdf,
    });
    const router = await open(failed("photo_unreadable"));
    expect(w.text()).toContain("No se lee bien la foto. Hazla otra vez");
    expect(w.text()).toContain("Este documento no tiene PDF");
    expect(w.findAll("button").some((b) => b.text() === "Reintentar")).toBe(false);
    expect((document.activeElement as HTMLElement).textContent?.trim()).toBe("Hacer otra foto");

    const photo = new File(["x"], "IMG.jpg", { type: "image/jpeg" });
    const input = w.get('[data-testid="photo-input"]');
    Object.defineProperty(input.element, "files", { value: [photo], configurable: true });
    await input.trigger("change");
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("documents");
    expect(useDocumentsStore().takePhotos()).toEqual([photo]);
    // Se recogen una sola vez.
    expect(useDocumentsStore().takePhotos()).toEqual([]);
  });

  it.each(["photo_too_large", "photo_invalid"] as const)(
    "%s también ofrece repetirla req('RF-IN-10')",
    async (failure) => {
      await open(failed(failure));
      expect(w.text()).toContain("Hazla otra vez con la cámara del móvil");
      expect(w.find('[data-testid="retake-photo"]').exists()).toBe(true);
    },
  );
});

describe("revisión: entre dos documentos", () => {
  const button = (text: string) => w.findAll("button").find((b) => b.text() === text);

  it("«Ver el otro» con cambios sin guardar pregunta antes req('RF-IN-06')", async () => {
    const router = await open(
      of("factura_proveedor", {
        duplicate_of: OTHER_ID,
        review_reasons: [reason({ code: "posible_duplicado", field: null, printed: null })],
      }),
    );
    await w.get('[data-field="number"] input').setValue("F-2");
    await w.get('[data-reason="posible_duplicado"] a').trigger("click");
    await flushPromises();
    expect(w.find('[role="dialog"]').exists()).toBe(true);
    expect(router.currentRoute.value.params.id).toBe(DOC_ID);
    expect((w.get('[data-field="number"] input').element as HTMLInputElement).value).toBe("F-2");
  });

  it("una respuesta que llega tarde no se pinta en otro documento req('RF-IN-06')", async () => {
    const router = await open(of("factura"));
    let late!: (value: unknown) => void;
    api.getDocument.mockReturnValueOnce(new Promise((resolve) => (late = resolve)));
    await router.push(`/documentos/${OTHER_ID}`);
    api.getDocument.mockResolvedValue({ ok: true, data: of("factura", { filename: "uno.pdf" }) });
    await router.push(`/documentos/${DOC_ID}`);
    await flushPromises();
    late({ ok: true, data: of("factura", { id: OTHER_ID, filename: "otro.pdf" }) });
    await flushPromises();
    expect(w.get("h1").text()).toBe("uno.pdf");
    expect(document.activeElement).toBe(w.get("h1").element);
  });

  it("un fallo de red que llega tarde no se pinta en otro documento req('RF-IN-06')", async () => {
    const router = await open(of("factura", { status: "ready" }));
    let fail!: (reason: unknown) => void;
    api.approveDocument.mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
    await press("Aprobar");
    expect(api.approveDocument).toHaveBeenCalledTimes(1);
    await router.push(`/documentos/${OTHER_ID}`);
    await flushPromises();
    fail(new TypeError("fetch failed"));
    await flushPromises();
    expect(w.get('[data-testid="review-message"]').text()).toBe("");
  });

  it("los clientes que llegan tarde no se ofrecen como proveedores req('RF-CM-02')", async () => {
    let late!: (value: unknown) => void;
    api.getCustomerCandidates.mockReturnValue(new Promise((resolve) => (late = resolve)));
    api.getSupplierCandidates.mockResolvedValue({
      ok: true,
      data: { same_tax_id: null, similar: [SUPPLIER] },
    });
    await open(of("factura"));
    api.correctExtraction.mockResolvedValue({ ok: true, data: of("factura_proveedor") });
    await kindSelect().setValue("factura_proveedor");
    await press("Guardar cambios");
    const customer = { ...SUPPLIER, id: OTHER_ID, name: "Cliente tardío" };
    late({ ok: true, data: { same_tax_id: null, similar: [customer] } });
    await flushPromises();
    expect(w.text()).toContain("Suministros Pérez");
    expect(w.text()).not.toContain("Cliente tardío");
    expect(w.text()).not.toContain("Hemos vuelto a buscar");
  });

  it("«Ir al primero» lleva a la tarjeta de un posible duplicado req('RF-IN-05')", async () => {
    const duplicate = reason({ code: "posible_duplicado", field: null, printed: null });
    await open(of("factura_proveedor", { duplicate_of: OTHER_ID, review_reasons: [duplicate] }));
    api.approveDocument.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.approvalBlocked,
      pendingReasons: [
        { code: "posible_duplicado", severity: "needs_acknowledgment", field: null },
      ],
    });
    await press("Aprobar");
    await button("Ir al primero")!.trigger("click");
    await flushPromises();
    const card = w.get('[data-reason="posible_duplicado"]').element;
    expect(card.contains(document.activeElement)).toBe(true);
  });
});
