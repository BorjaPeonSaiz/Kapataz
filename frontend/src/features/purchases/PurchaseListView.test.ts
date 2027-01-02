import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({ listPurchases: vi.fn(), searchSuppliers: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import type { Purchase, PurchaseTotals } from "./api";
import PurchaseListView from "./PurchaseListView.vue";
import { periodRange } from "./usePurchaseQuery";

const PEREZ = { id: "5a111111-1111-4111-8111-111111111111", name: "Suministros Pérez" };
const TOTALS: PurchaseTotals = {
  base: "1520.00",
  tax: "319.20",
  total: "1839.20",
  invoice_count: 3,
};
const purchase = (id: string, over: Partial<Purchase> = {}): Purchase => ({
  id,
  document_id: `doc-${id}`,
  kind: "invoice",
  supplier: PEREZ,
  number: "2026/118",
  issue_date: "2026-11-12",
  printed_total: "184.30",
  is_credit_note: false,
  ...over,
});
const page = (
  items: Purchase[] = [purchase("A")],
  next: string | null = null,
  totals: PurchaseTotals | null = TOTALS,
) => ({ ok: true, data: { items, next_cursor: next, totals } });

let w: VueWrapper;
async function open(path = "/compras") {
  const stub = { template: "<div />" };
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/compras", name: "purchases", component: PurchaseListView },
      { path: "/documentos", name: "documents", component: stub },
      { path: "/compras/proveedores", name: "suppliers", component: stub },
      { path: "/documentos/:id", name: "document-review", component: stub },
    ],
  });
  await router.push(path);
  w = mount(PurchaseListView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return router;
}
const press = async (text: string) => {
  await w
    .findAll("button")
    .find((b) => b.text() === text)!
    .trigger("click");
  await flushPromises();
};
const cards = () => w.findAll('[data-testid="purchase-card"]');
const plain = (text: string) => text.replace(/\s+/g, " ");
const totalsBox = () => w.find('[data-testid="purchase-totals"]');

beforeEach(() => {
  // Solo la fecha: 26 de diciembre de 2026, cuarto trimestre.
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-26T10:00:00Z") });
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.listPurchases.mockResolvedValue(page());
  api.searchSuppliers.mockResolvedValue({
    ok: true,
    data: { items: [{ ...PEREZ, tax_id: "B12345674" }] },
  });
});
afterEach(() => {
  w.unmount();
  vi.useRealTimers();
});

describe("PurchaseListView", () => {
  it("abre con el trimestre en curso y el total que da el servidor req('RF-CM-01') req('RN-16')", async () => {
    await open();
    expect(api.listPurchases).toHaveBeenCalledExactlyOnceWith({
      from: "2026-10-01",
      to: "2026-12-31",
    });
    const text = plain(totalsBox().text());
    expect(text).toContain("3 facturas");
    expect(text).toContain("Base 1520,00 € · IVA 319,20 €");
    expect(text).toContain("Total 1839,20 €");
    expect(text).toContain("Solo cuentan las facturas");
  });

  it("cada fila dice qué es y abre su documento, con vuelta a Compras req('RF-CM-01')", async () => {
    api.listPurchases.mockResolvedValue(
      page([
        purchase("A"),
        purchase("B", { is_credit_note: true, printed_total: "-20.00", number: "AB-1" }),
        purchase("C", { kind: "delivery_note", printed_total: null, number: null }),
      ]),
    );
    await open();
    const [invoice, credit, note] = cards();
    expect(plain(invoice!.text())).toContain("Factura 2026/118 · 12/11/2026");
    expect(invoice!.attributes("href")).toBe("/documentos/doc-A?desde=compras");
    expect(invoice!.text()).not.toContain("Abono");
    expect(credit!.text()).toContain("Abono");
    expect(plain(credit!.text())).toContain("−20,00 €");
    expect(plain(note!.text())).toContain("Albarán · 12/11/2026");
    expect(note!.text()).toContain("Sin importe");
  });

  it("«Ver más» añade la página y conserva el total req('RF-CM-01') req('RN-16')", async () => {
    api.listPurchases.mockResolvedValueOnce(page([purchase("A")], "c2"));
    api.listPurchases.mockResolvedValueOnce(page([purchase("B")], null, null));
    await open();
    await press("Ver más");
    expect(api.listPurchases).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: "c2" }));
    expect(cards()).toHaveLength(2);
    expect(plain(totalsBox().text())).toContain("Total 1839,20 €");
  });

  it("la clase y el periodo viven en la URL y se piden al servidor req('RF-CM-01')", async () => {
    const router = await open();
    await press("Albaranes");
    expect(router.currentRoute.value.query).toEqual({ clase: "delivery_note" });
    expect(w.get("[aria-pressed=true]").text()).toBe("Albaranes");
    await w.get("select").setValue("last_year");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({
      clase: "delivery_note",
      periodo: "last_year",
    });
    expect(api.listPurchases).toHaveBeenLastCalledWith({
      kind: "delivery_note",
      from: "2025-01-01",
      to: "2025-12-31",
    });
  });

  it("las fechas a mano parten del periodo que se veía y no se piden incompletas req('RF-CM-01')", async () => {
    const router = await open("/compras?periodo=month");
    await w.get("select").setValue("range");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({
      periodo: "range",
      desde: "2026-12-01",
      hasta: "2026-12-31",
    });
    api.listPurchases.mockClear();
    await w.findAll("input[type=date]")[1]!.setValue("2026-11-01");
    await flushPromises();
    expect(w.text()).toContain("Pon las dos fechas, la primera antes que la segunda.");
    expect(cards()).toHaveLength(0);
    expect(totalsBox().exists()).toBe(false);

    await w.findAll("input[type=date]")[0]!.setValue("2026-10-15");
    await vi.waitFor(() =>
      expect(api.listPurchases).toHaveBeenLastCalledWith({ from: "2026-10-15", to: "2026-11-01" }),
    );
    expect(api.listPurchases).toHaveBeenCalledTimes(1);
  });

  it("filtra por el proveedor elegido y, al vaciar el campo, por ninguno req('RF-CM-02')", async () => {
    const router = await open();
    const combo = w.get<HTMLInputElement>("[role=combobox]");
    await combo.setValue("Sum");
    await vi.waitFor(() => expect(api.searchSuppliers).toHaveBeenLastCalledWith("Sum"));
    await flushPromises();
    const option = w.get("[role=option]");
    expect(option.text()).toContain("B12345674");
    await option.trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ proveedor: PEREZ.id });
    expect(combo.element.value).toBe("Suministros Pérez");
    expect(api.listPurchases).toHaveBeenLastCalledWith(
      expect.objectContaining({ supplier_id: PEREZ.id }),
    );

    await combo.setValue("");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({});
  });

  it("al recargar con un proveedor enseña su nombre, que no va en la URL req('RF-CM-02')", async () => {
    await open(`/compras?proveedor=${PEREZ.id}`);
    const combo = w.get<HTMLInputElement>("[role=combobox]");
    expect(combo.element.value).toBe("Suministros Pérez");
    // Escribir sin elegir no cambia el filtro: al salir vuelve el nombre.
    await combo.setValue("Otra cosa");
    await combo.trigger("blur");
    expect(combo.element.value).toBe("Suministros Pérez");
  });

  it("buscar otro proveedor no borra lo que se escribe req('RF-CM-02')", async () => {
    api.listPurchases.mockImplementation(async (o: { limit?: number }) =>
      page(o.limit ? [purchase("A")] : []),
    );
    await open(`/compras?proveedor=${PEREZ.id}`);
    const combo = w.get<HTMLInputElement>("[role=combobox]");
    expect(combo.element.value).toBe("Suministros Pérez");
    api.searchSuppliers.mockResolvedValue({ ok: true, data: { items: [] } });
    combo.element.focus();
    await combo.setValue("Saltoki");
    await vi.waitFor(() => expect(api.searchSuppliers).toHaveBeenLastCalledWith("Saltoki"));
    await flushPromises();
    expect(combo.element.value).toBe("Saltoki");
    await combo.trigger("blur");
    expect(combo.element.value).toBe("Suministros Pérez");
  });

  it("sin ninguna compra explica por dónde empezar req('RF-CM-01')", async () => {
    api.listPurchases.mockResolvedValue(page([]));
    await open();
    expect(w.text()).toContain("Todavía no tienes compras");
    expect(totalsBox().exists()).toBe(false);
    expect(w.findAll("a").map((a) => a.attributes("href"))).toEqual([
      "/compras/proveedores",
      "/documentos",
    ]);
  });

  it("si las hay fuera de los filtros lo dice y «Ver todas» las enseña req('RF-CM-01')", async () => {
    api.listPurchases.mockImplementation(async (o: { from?: string }) =>
      page(o.from ? [] : [purchase("A")]),
    );
    const router = await open(`/compras?proveedor=${PEREZ.id}&clase=offer`);
    expect(w.text()).toContain("No hay compras con estos filtros.");
    expect(w.text()).not.toContain("Todavía no tienes compras");
    await press("Ver todas");
    expect(router.currentRoute.value.query).toEqual({ periodo: "all" });
    expect(api.listPurchases).toHaveBeenLastCalledWith({});
    expect(cards()).toHaveLength(1);
  });

  it("mientras cargan los filtros nuevos no enseña los importes de los anteriores req('RN-16')", async () => {
    await open();
    const amounts = () => w.get('[data-testid="purchase-amounts"]').classes();
    expect(amounts()).not.toContain("invisible");
    let done!: (value: unknown) => void;
    api.listPurchases.mockReturnValueOnce(new Promise((resolve) => (done = resolve)));
    await w.get("select").setValue("year");
    await flushPromises();
    expect(amounts()).toContain("invisible");
    done(page());
    await flushPromises();
    expect(amounts()).not.toContain("invisible");
  });

  it("con un fallo no deja a la vista el total de otro periodo req('RNF-10')", async () => {
    await open();
    api.listPurchases.mockResolvedValueOnce({ ok: false, status: 500 });
    await w.get("select").setValue("year");
    await flushPromises();
    expect(w.text()).toContain("No se han podido cargar las compras");
    expect(totalsBox().exists()).toBe(false);
    await press("Volver a intentarlo");
    expect(totalsBox().exists()).toBe(true);
  });

  it("sin suscripción se siguen viendo req('RN-12')", async () => {
    useQuotesStore().readOnly = true;
    await open();
    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(cards()).toHaveLength(1);
  });
});

describe("periodRange", () => {
  it.each([
    ["month", "2028-02-10", "2028-02-01", "2028-02-29"],
    ["month", "2026-12-31", "2026-12-01", "2026-12-31"],
    ["quarter", "2026-07-01", "2026-07-01", "2026-09-30"],
    ["year", "2026-05-05", "2026-01-01", "2026-12-31"],
    ["last_year", "2026-01-01", "2025-01-01", "2025-12-31"],
  ] as const)("%s en %s req('RF-CM-01')", (period, today, start, end) => {
    expect(periodRange(period, today)).toEqual({ start, end });
  });
  it("todas las fechas y las escritas a mano no tienen periodo req('RF-CM-01')", () => {
    expect(periodRange("all")).toBeNull();
    expect(periodRange("range")).toBeNull();
  });
});
