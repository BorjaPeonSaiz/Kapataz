import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter, RouterView, type Router } from "vue-router";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({
  searchSuppliers: vi.fn(),
  getSupplier: vi.fn(),
  updateSupplier: vi.fn(),
  mergeSuppliers: vi.fn(),
  deleteSupplier: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import type { SupplierDetail } from "./api";
import SupplierListView from "./SupplierListView.vue";
import SupplierView from "./SupplierView.vue";

const supplier = (id: string, over: Partial<SupplierDetail> = {}): SupplierDetail => ({
  id,
  name: `Proveedor ${id}`,
  tax_id: null,
  address: null,
  lock_version: 0,
  purchase_count: 0,
  ...over,
});
const PEREZ = supplier("perez", {
  name: "Suministros Pérez",
  tax_id: "B12345674",
  address: "Calle Mayor 1",
  lock_version: 3,
  purchase_count: 4,
});
const SUM = supplier("sum", { name: "Sum. Pérez", lock_version: 1, purchase_count: 2 });
const ok = <T>(data: T) => ({ ok: true as const, data });
const fail = (status: number, type?: string) => ({ ok: false as const, status, type });

let w: VueWrapper;
let router: Router;
let known: Record<string, SupplierDetail>;

async function open(path: string) {
  const stub = { template: "<div />" };
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/compras", name: "purchases", component: stub },
      { path: "/compras/proveedores", name: "suppliers", component: SupplierListView },
      { path: "/compras/proveedores/:id", name: "supplier", component: SupplierView, props: true },
    ],
  });
  await router.push(path);
  w = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
}
const button = (text: string) => w.findAll("button").find((b) => b.text() === text);
const press = async (text: string) => {
  await button(text)!.trigger("click");
  await flushPromises();
};
const field = (label: string) => {
  const found = w.findAll("label").find((l) => l.text() === label)!;
  return w.get(`[id="${found.attributes("for")}"]`);
};
const sheetConfirm = () => w.get('[data-testid="sheet-confirm"]');
const confirm = async () => {
  await sheetConfirm().trigger("click");
  await flushPromises();
};
async function pickOther() {
  await press("Fusionar con otro");
  await w.get('[role="option"]').trigger("click");
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  known = { perez: PEREZ, sum: SUM };
  api.getSupplier.mockImplementation(async (id: string) => (known[id] ? ok(known[id]) : fail(404)));
  api.searchSuppliers.mockResolvedValue(
    ok({ items: [PEREZ, SUM].map(({ id, name, tax_id }) => ({ id, name, tax_id })) }),
  );
});
afterEach(() => {
  w.unmount();
  vi.useRealTimers();
});

describe("SupplierListView", () => {
  it("enseña los proveedores con su NIF y lleva a su ficha req('RF-CM-02')", async () => {
    await open("/compras/proveedores");
    const rows = w.findAll('[data-testid="supplier-row"]');
    expect(rows.map((r) => r.text())).toEqual(["Suministros PérezB12345674", "Sum. PérezSin NIF"]);
    expect(rows[1]!.attributes("href")).toBe("/compras/proveedores/sum");
    expect(w.text()).not.toContain("como mucho");
  });

  it("busca al escribir, y distingue no encontrar de no tener ninguno req('RF-CM-02')", async () => {
    vi.useFakeTimers();
    api.searchSuppliers.mockResolvedValue(ok({ items: [] }));
    await open("/compras/proveedores");
    expect(w.text()).toContain("Todavía no tienes proveedores");
    await field("Buscar por nombre o NIF").setValue(" cables ");
    await vi.advanceTimersByTimeAsync(300);
    expect(api.searchSuppliers).toHaveBeenLastCalledWith("cables");
    expect(w.text()).toContain("Ningún proveedor coincide con «cables»");
  });

  it("con 20 dice que puede haber más req('RF-CM-02')", async () => {
    const items = Array.from({ length: 20 }, (_, n) => ({
      id: `${n}`,
      name: `P${n}`,
      tax_id: null,
    }));
    api.searchSuppliers.mockResolvedValue(ok({ items }));
    await open("/compras/proveedores");
    expect(w.text()).toContain("Aquí salen 20 como mucho");
  });

  it("si falla, se reintenta req('RF-CM-02')", async () => {
    api.searchSuppliers.mockResolvedValueOnce(fail(500));
    await open("/compras/proveedores");
    expect(w.text()).toContain("No se han podido cargar los proveedores.");
    await press("Volver a intentarlo");
    expect(w.findAll('[data-testid="supplier-row"]')).toHaveLength(2);
  });
});

describe("SupplierView", () => {
  it("con compras no ofrece borrar, dice por qué y lleva a ellas req('RF-CM-02')", async () => {
    await open("/compras/proveedores/perez");
    expect(w.get("h1").text()).toBe("Suministros Pérez");
    expect(w.text()).toContain("Tiene 4 compras, así que no se puede borrar.");
    expect(button("Borrar proveedor")).toBeUndefined();
    const link = w.findAll("a").find((a) => a.text() === "Ver sus compras")!;
    expect(link.attributes("href")).toBe("/compras?proveedor=perez&periodo=all");
  });

  it("corrige los datos y manda la versión leída req('RF-CM-02')", async () => {
    api.updateSupplier.mockResolvedValue(ok({ ...PEREZ, name: "Pérez, S. L.", lock_version: 4 }));
    await open("/compras/proveedores/perez");
    await press("Corregir datos");
    await field("Nombre").setValue(" Pérez, S. L. ");
    await field("Domicilio").setValue("");
    await confirm();
    expect(api.updateSupplier).toHaveBeenCalledExactlyOnceWith("perez", {
      name: "Pérez, S. L.",
      tax_id: "B12345674",
      address: null,
      lock_version: 3,
    });
    expect(w.get("h1").text()).toBe("Pérez, S. L.");
    expect(w.text()).toContain("Datos del proveedor guardados.");
    expect(document.activeElement).toBe(w.get("h1").element);
  });

  it("sin nombre no guarda, y un NIF repetido lleva a fusionar req('RF-CM-02')", async () => {
    await open("/compras/proveedores/perez");
    await press("Corregir datos");
    await field("Nombre").setValue("  ");
    await confirm();
    expect(api.updateSupplier).not.toHaveBeenCalled();
    expect(w.text()).toContain("Escribe el nombre del proveedor.");

    await field("Nombre").setValue("Pérez");
    api.updateSupplier.mockResolvedValueOnce(fail(409, PROBLEM.supplierTaxIdTaken));
    await confirm();
    expect(w.text()).toContain("Si es el mismo, vuelve y fusiónalos.");
    api.updateSupplier.mockResolvedValueOnce(fail(422, PROBLEM.taxIdInvalid));
    await confirm();
    expect(w.text()).toContain("El NIF solo lleva letras y números.");
  });

  it("cambiado en otra pestaña, lo dice y carga lo último req('RF-CM-02')", async () => {
    await open("/compras/proveedores/perez");
    await press("Corregir datos");
    known.perez = { ...PEREZ, name: "Nombre de otra pestaña", lock_version: 4 };
    api.updateSupplier.mockResolvedValue(fail(409, PROBLEM.dataModified));
    await confirm();
    expect(w.find('[role="dialog"]').exists()).toBe(false);
    expect(w.text()).toContain("ha cambiado en otro sitio");
    expect(w.get("h1").text()).toBe("Nombre de otra pestaña");
  });

  it("fusiona el otro en este con los datos de los dos a la vista req('RF-CM-02')", async () => {
    api.mergeSuppliers.mockResolvedValue(ok({ ...PEREZ, lock_version: 4, purchase_count: 6 }));
    await open("/compras/proveedores/perez");
    await press("Fusionar con otro");
    expect(sheetConfirm().attributes("aria-disabled")).toBeDefined();
    // No se ofrece fusionarlo consigo mismo.
    expect(w.findAll('[role="option"]').map((o) => o.text())).toEqual(["Sum. Pérez"]);
    await w.get('[role="option"]').trigger("click");
    await flushPromises();

    const dialog = w.get('[role="dialog"]').text();
    for (const shown of ["Calle Mayor 1", "4 compras", "2 compras", "No se puede deshacer"]) {
      expect(dialog).toContain(shown);
    }
    const summary = w.get('[data-testid="merge-summary"]');
    expect(summary.text()).toContain("Se moverán 2 compras a «Suministros Pérez»");
    expect(summary.text()).not.toContain("toma del otro");
    await confirm();
    expect(api.mergeSuppliers).toHaveBeenCalledExactlyOnceWith("perez", {
      absorbed_id: "sum",
      lock_version: 3,
      absorbed_lock_version: 1,
    });
    expect(w.text()).toContain("Proveedores fusionados en «Suministros Pérez».");
    expect(w.text()).toContain("6 compras");
  });

  it("al quedarse con el otro, la ficha pasa a ser la suya req('RF-CM-02')", async () => {
    api.mergeSuppliers.mockResolvedValue(ok({ ...SUM, lock_version: 2, purchase_count: 6 }));
    await open("/compras/proveedores/perez");
    await pickOther();
    await w.get('input[type="radio"][value="sum"]').setValue();
    const summary = w.get('[data-testid="merge-summary"]').text();
    expect(summary).toContain("4 compras a «Sum. Pérez»");
    expect(summary).toContain("toma del otro el NIF o el domicilio que le falta");
    await confirm();
    expect(api.mergeSuppliers).toHaveBeenCalledExactlyOnceWith("sum", {
      absorbed_id: "perez",
      lock_version: 1,
      absorbed_lock_version: 3,
    });
    expect(router.currentRoute.value.params.id).toBe("sum");
    expect(w.get("h1").text()).toBe("Sum. Pérez");
    expect(w.text()).toContain("Proveedores fusionados en «Sum. Pérez».");
  });

  it("avisa si los NIF son distintos req('RF-CM-02')", async () => {
    known.sum = { ...SUM, tax_id: "FR12345678901" };
    await open("/compras/proveedores/perez");
    await pickOther();
    expect(w.text()).toContain(
      "Si llega otra compra con el NIF FR12345678901, se creará otra vez.",
    );
  });

  it("al volver a escribir, el elegido deja de valer req('RF-CM-02')", async () => {
    await open("/compras/proveedores/perez");
    await pickOther();
    expect(sheetConfirm().attributes("aria-disabled")).toBeUndefined();
    await field("El otro proveedor").setValue("Sum. Pé");
    await flushPromises();
    expect(sheetConfirm().attributes("aria-disabled")).toBeDefined();
    expect(w.find('[data-testid="merge-summary"]').exists()).toBe(false);
  });

  it("escribir el nombre de otra opción no deja elegido al anterior req('RF-CM-02')", async () => {
    const sum2 = supplier("sum2", { name: "Sum. Pérez 2" });
    api.searchSuppliers.mockResolvedValue(
      ok({ items: [SUM, sum2].map(({ id, name, tax_id }) => ({ id, name, tax_id })) }),
    );
    await open("/compras/proveedores/perez");
    await pickOther();
    expect(w.find('[data-testid="merge-summary"]').exists()).toBe(true);
    await field("El otro proveedor").setValue("Sum. Pérez 2");
    await flushPromises();
    expect(w.find('[data-testid="merge-summary"]').exists()).toBe(false);
    await confirm();
    expect(api.mergeSuppliers).not.toHaveBeenCalled();
  });

  it("sin otro con quien fusionarlo lo dice, y una búsqueda sin resultados también req('RF-CM-02')", async () => {
    vi.useFakeTimers();
    api.searchSuppliers.mockResolvedValue(
      ok({ items: [{ id: PEREZ.id, name: PEREZ.name, tax_id: PEREZ.tax_id }] }),
    );
    await open("/compras/proveedores/perez");
    await press("Fusionar con otro");
    expect(w.text()).toContain("No tienes ningún otro proveedor");
    api.searchSuppliers.mockResolvedValue({ ok: false, status: 0, offline: true });
    await field("El otro proveedor").setValue("cables");
    await vi.advanceTimersByTimeAsync(250);
    expect(w.text()).not.toContain("No tienes ningún otro proveedor");
    expect(w.text()).toContain("conexión");
    api.searchSuppliers.mockResolvedValue(ok({ items: [] }));
    await field("El otro proveedor").setValue("cable");
    await vi.advanceTimersByTimeAsync(250);
    expect(w.text()).toContain("Ningún proveedor coincide con «cable».");
    expect(w.text()).not.toContain("conexión");
  });

  it("al volver tras un conflicto, la ficha se carga otra vez req('RF-CM-02')", async () => {
    await open("/compras/proveedores/perez");
    await pickOther();
    api.mergeSuppliers.mockResolvedValue(fail(409, PROBLEM.dataModified));
    await confirm();
    known.perez = { ...PEREZ, name: "Pérez e Hijos", lock_version: 4 };
    await press("Volver");
    expect(w.get("h1").text()).toBe("Pérez e Hijos");
    expect(document.activeElement).toBe(w.get("h1").element);
  });

  it("si uno cambia entretanto, hay que volver a elegirlo req('RF-CM-02')", async () => {
    api.mergeSuppliers.mockResolvedValue(fail(409, PROBLEM.dataModified));
    await open("/compras/proveedores/perez");
    await pickOther();
    await confirm();
    expect(w.text()).toContain("Elígelo otra vez.");
    expect(sheetConfirm().attributes("aria-disabled")).toBeDefined();
  });

  it("sin compras se borra, con confirmación, y vuelve al listado req('RF-CM-02')", async () => {
    known.sum = { ...SUM, purchase_count: 0 };
    api.deleteSupplier.mockResolvedValue(ok(null));
    await open("/compras/proveedores/sum");
    await press("Borrar proveedor");
    expect(api.deleteSupplier).not.toHaveBeenCalled();
    await confirm();
    expect(api.deleteSupplier).toHaveBeenCalledExactlyOnceWith("sum", 1);
    expect(router.currentRoute.value.name).toBe("suppliers");
  });

  it("si le llega una compra antes de borrarlo, no se borra y lo dice req('RF-CM-02')", async () => {
    known.sum = { ...SUM, purchase_count: 0 };
    await open("/compras/proveedores/sum");
    await press("Borrar proveedor");
    known.sum = { ...SUM, purchase_count: 1 };
    api.deleteSupplier.mockResolvedValue(fail(409, PROBLEM.supplierHasPurchases));
    await confirm();
    expect(w.text()).toContain("Este proveedor tiene compras.");
    expect(w.text()).toContain("Tiene 1 compra, así que no se puede borrar.");
    expect(button("Borrar proveedor")).toBeUndefined();
  });

  it("sin suscripción se ve, pero no se cambia req('RN-12')", async () => {
    useQuotesStore().readOnly = true;
    await open("/compras/proveedores/perez");
    expect(w.text()).toContain("Puedes ver tus proveedores, pero no cambiarlos.");
    for (const action of ["Corregir datos", "Fusionar con otro", "Borrar proveedor"]) {
      expect(button(action)).toBeUndefined();
    }
  });

  it("uno que no existe lo dice, sin reintento req('RN-10')", async () => {
    await open("/compras/proveedores/otro");
    expect(w.text()).toContain("Este proveedor ya no existe.");
    expect(button("Volver a intentarlo")).toBeUndefined();
  });
});
