import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({ listInvoices: vi.fn(), getOverdue: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const quotesApi = vi.hoisted(() => ({ listQuotes: vi.fn() }));
vi.mock("@/features/quotes/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/quotes/api")>()),
  ...quotesApi,
}));

import type { InvoiceCounts } from "./api";
import InvoiceListView from "./InvoiceListView.vue";
import { OTHER_ID, summary, testRouter } from "./testing";

let wrapper: VueWrapper | null = null;
const counts = (over: Partial<InvoiceCounts> = {}): InvoiceCounts => ({
  all: 2,
  draft: 0,
  unpaid: 2,
  overdue: 0,
  paid: 0,
  refund_due: 0,
  ...over,
});
const page = (items = [summary()], next: string | null = null, over = {}) => ({
  ok: true,
  data: { items, next_cursor: next, counts: counts(over) },
});

async function mountList(path = "/facturas") {
  const router = testRouter();
  await router.push(path);
  await router.isReady();
  wrapper = mount(InvoiceListView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return { w: wrapper, router };
}
const button = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text().startsWith(text));
const hrefs = (w: VueWrapper) => w.findAll("a").map((a) => a.attributes("href"));

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.listInvoices.mockResolvedValue(page());
  api.getOverdue.mockResolvedValue({ ok: true, data: { count: 0, amount: "0.00" } });
  quotesApi.listQuotes.mockResolvedValue({ ok: true, data: { items: [] } });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
});

describe("InvoiceListView", () => {
  it("lista las facturas y anuncia cuántas hay req('RF-FA-06')", async () => {
    const { w } = await mountList();
    expect(w.get("h1").text()).toBe("Facturas");
    expect(w.text()).toContain("F-2026-0007");
    expect(w.get("p[role=status]").text()).toBe("2 facturas");
  });

  it("muestra el esqueleto mientras carga req('RNF-10')", async () => {
    api.listInvoices.mockReturnValue(new Promise(() => {}));
    const { w } = await mountList();
    expect(w.find("[data-testid=skeleton]").exists()).toBe(true);
    expect(w.get("p[role=status]").text()).toBe("Cargando facturas");
  });

  it("el filtro vive en la URL y marca el botón activo req('RF-FA-06')", async () => {
    const { w, router } = await mountList();
    expect(w.get("[aria-pressed=true]").text()).toBe("Todas (2)");
    await button(w, "Sin cobrar")!.trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.estado).toBe("unpaid");
    expect(api.listInvoices).toHaveBeenLastCalledWith(expect.objectContaining({ state: "unpaid" }));
    expect(w.get("[aria-pressed=true]").text()).toBe("Sin cobrar (2)");
  });

  it("«Hay que devolver» solo sale si hay alguna o es el filtro activo req('RF-FA-06')", async () => {
    const { w } = await mountList();
    expect(button(w, "Hay que devolver")).toBeUndefined();
    w.unmount();

    api.listInvoices.mockResolvedValue(page([summary()], null, { refund_due: 1 }));
    const withRefund = await mountList();
    expect(button(withRefund.w, "Hay que devolver")!.text()).toContain("(1)");
    withRefund.w.unmount();

    api.listInvoices.mockResolvedValue(page([]));
    const active = await mountList("/facturas?estado=refund_due");
    expect(button(active.w, "Hay que devolver")!.attributes("aria-pressed")).toBe("true");
  });

  it("la búsqueda espera 400 ms y conserva el espacio entre dos palabras req('RF-FA-06')", async () => {
    vi.useFakeTimers();
    const { w, router } = await mountList();
    const input = w.get<HTMLInputElement>("input[type=search]");
    await input.setValue("Bar ");
    await vi.advanceTimersByTimeAsync(399);
    expect(router.currentRoute.value.query.q).toBeUndefined();
    await vi.advanceTimersByTimeAsync(2);
    await nextTick();
    expect(router.currentRoute.value.query.q).toBe("Bar");
    expect(input.element.value).toBe("Bar ");
    expect(api.listInvoices).toHaveBeenLastCalledWith(expect.objectContaining({ q: "Bar" }));
  });

  it("«Ver más» añade la página siguiente y lleva el foco al primer elemento nuevo req('RF-FA-06') req('RNF-10')", async () => {
    api.listInvoices.mockResolvedValueOnce(page([summary()], "c2"));
    api.listInvoices.mockResolvedValueOnce(
      page([summary({ id: OTHER_ID, number: "F-2026-0006" })], null),
    );
    const { w } = await mountList();
    await button(w, "Ver más")!.trigger("click");
    await flushPromises();
    expect(api.listInvoices).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: "c2" }));
    expect(button(w, "Ver más")).toBeUndefined();
    expect(document.activeElement?.getAttribute("href")).toBe(`/facturas/${OTHER_ID}`);
  });

  it("una respuesta vieja no pisa a la nueva req('RF-FA-06')", async () => {
    let late!: (value: unknown) => void;
    api.listInvoices.mockReturnValueOnce(new Promise((resolve) => (late = resolve)));
    const { w } = await mountList();
    api.listInvoices.mockResolvedValue(page([summary({ number: "F-2026-0002" })]));
    await button(w, "Cobradas")!.trigger("click");
    await flushPromises();
    late(page([summary({ number: "F-2026-0001" })]));
    await flushPromises();
    expect(w.text()).toContain("F-2026-0002");
    expect(w.text()).not.toContain("F-2026-0001");
  });

  it("sin facturas propone crearla y, si hay un presupuesto aceptado, facturarlo req('RF-FA-06')", async () => {
    api.listInvoices.mockResolvedValue(page([]));
    const { w } = await mountList();
    expect(w.text()).toContain("Todavía no tienes facturas");
    expect(hrefs(w)).toContain("/facturas/nueva");
    expect(hrefs(w)).not.toContain("/presupuestos?estado=accepted");
    w.unmount();

    quotesApi.listQuotes.mockResolvedValue({ ok: true, data: { items: [{ id: "q" }] } });
    const { w: again } = await mountList();
    expect(hrefs(again)).toContain("/presupuestos?estado=accepted");
  });

  it("sin resultados ofrece quitar el filtro o la búsqueda req('RF-FA-06')", async () => {
    api.listInvoices.mockResolvedValue(page([]));
    const { w, router } = await mountList("/facturas?estado=overdue");
    expect(w.text()).toContain("No hay facturas en «Vencidas».");
    await button(w, "Ver todas")!.trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.estado).toBeUndefined();
    w.unmount();

    const { w: searched, router: r2 } = await mountList("/facturas?q=zzz");
    expect(searched.text()).toContain("No hay facturas que coincidan con «zzz».");
    await searched
      .findAll("button")
      .filter((b) => b.text() === "Borrar la búsqueda")
      .at(-1)!
      .trigger("click");
    await flushPromises();
    expect(r2.currentRoute.value.query.q).toBeUndefined();
  });

  it("sin conexión y con un error del servidor lo dice y deja reintentar req('RNF-10')", async () => {
    api.listInvoices.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    const { w } = await mountList();
    expect(w.text()).toContain("Sin conexión. Las facturas se cargarán cuando vuelva.");
    api.listInvoices.mockResolvedValueOnce({ ok: false, status: 500 });
    await button(w, "Volver a intentarlo")!.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("No se han podido cargar las facturas");
    await button(w, "Volver a intentarlo")!.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("F-2026-0007");
  });

  it("en solo lectura no se crea, pero se exporta req('RN-12')", async () => {
    useQuotesStore().readOnly = true;
    const { w } = await mountList();
    expect(hrefs(w)).not.toContain("/facturas/nueva");
    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(button(w, "Exportar")).toBeDefined();
  });
});
