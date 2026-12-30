import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({
  listCatalogItems: vi.fn(),
  createCatalogItem: vi.fn(),
  updateCatalogItem: vi.fn(),
  archiveCatalogItem: vi.fn(),
  restoreCatalogItem: vi.fn(),
  listCatalogSuggestions: vi.fn(),
  acceptCatalogSuggestion: vi.fn(),
  dismissCatalogSuggestion: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import { catalogItem, testRouter } from "@/features/quotes/testing";
import type { CatalogSuggestion } from "./api";
import CatalogView from "./CatalogView.vue";

let wrapper: VueWrapper | null = null;
const ok = <T>(data: T) => ({ ok: true as const, data });
const money = (s: string) => s.replace(/\s/g, " ");
const LIGHT = catalogItem({ is_material: true });
const SOCKET = catalogItem({ id: "k2", concept: "Enchufe", reference_price: "12.50" });
const suggestion = (over: Partial<CatalogSuggestion> = {}): CatalogSuggestion => ({
  concept: "Cuadro eléctrico",
  unit: "ud",
  reference_price: "320.00",
  sample_count: 5,
  min: "300.00",
  max: "350.00",
  excluded_count: 1,
  ...over,
});

async function mountCatalog() {
  const router = testRouter();
  await router.push("/catalogo");
  wrapper = mount(CatalogView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return wrapper;
}
const button = (w: VueWrapper, text: string) => w.findAll("button").find((b) => b.text() === text);
const click = async (w: VueWrapper, text: string) => {
  await button(w, text)!.trigger("click");
  await flushPromises();
};
const items = (w: VueWrapper) => w.findAll("[data-item-id]");
const rows = (w: VueWrapper) => w.findAll("[data-testid=suggestion]");
const openSuggestions = async (w: VueWrapper) => {
  await w
    .findAll("button")
    .find((b) => b.text().startsWith("Sugerencias de tu histórico"))!
    .trigger("click");
};

beforeEach(() => {
  setActivePinia(createPinia());
  vi.resetAllMocks();
  api.listCatalogItems.mockResolvedValue(ok({ items: [LIGHT, SOCKET] }));
  api.listCatalogSuggestions.mockResolvedValue(ok({ items: [] }));
  api.dismissCatalogSuggestion.mockResolvedValue(ok(true));
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("CatalogView", () => {
  it("lista por orden alfabético con precio, unidad y material req('RF-CF-02')", async () => {
    const w = await mountCatalog();

    expect(items(w).map((i) => i.get("p").text())).toEqual(["Enchufe", "Punto de luz"]);
    expect(money(items(w)[0]!.text())).toContain("12,50 € por ud");
    expect(items(w)[0]!.find("[data-testid=material-tag]").exists()).toBe(false);
    expect(items(w)[1]!.get("[data-testid=material-tag]").text()).toBe("Material");
    expect(button(w, "Activos")!.attributes("aria-pressed")).toBe("true");
    expect(button(w, "Eliminar")).toBeUndefined();
  });

  it("archivar no borra: lo dice y se puede deshacer req('RF-CF-02')", async () => {
    api.archiveCatalogItem.mockResolvedValue(ok(SOCKET));
    api.restoreCatalogItem.mockResolvedValue(ok(SOCKET));
    const w = await mountCatalog();

    await items(w)[0]!.get("[data-action=archive]").trigger("click");
    await flushPromises();
    expect(api.archiveCatalogItem).toHaveBeenCalledWith("k2");
    expect(w.text()).toContain("Concepto «Enchufe» archivado.");

    await click(w, "Deshacer");
    expect(api.restoreCatalogItem).toHaveBeenCalledWith("k2");
    expect(document.activeElement).toBe(w.get("h1").element);
  });

  it("«Archivados» pide los archivados y ofrece «Restaurar» req('RF-CF-02')", async () => {
    const w = await mountCatalog();
    await click(w, "Archivados");

    expect(api.listCatalogItems).toHaveBeenLastCalledWith({ archived: true, q: "" });
    expect(w.find("[data-action=restore]").exists()).toBe(true);
    expect(w.find("[data-action=archive]").exists()).toBe(false);
  });

  it("la búsqueda espera a que se deje de escribir req('RF-CF-02')", async () => {
    vi.useFakeTimers();
    const w = await mountCatalog();
    api.listCatalogItems.mockClear();
    api.listCatalogItems.mockResolvedValue(ok({ items: [] }));

    await w.get("input[type=search]").setValue("grifo");
    await vi.advanceTimersByTimeAsync(299);
    expect(api.listCatalogItems).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await flushPromises();

    expect(api.listCatalogItems).toHaveBeenCalledExactlyOnceWith({ archived: false, q: "grifo" });
    expect(w.text()).toContain("No hay resultados para «grifo».");
  });

  it("un nombre repetido avisa en el campo y no cierra la hoja req('RF-CF-02')", async () => {
    api.createCatalogItem.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.catalogItemDuplicate,
    });
    const w = await mountCatalog();
    await click(w, "Añadir concepto");
    const dialog = w.get("[role=dialog]");
    const [concept, price] = dialog.findAll("input");
    await concept!.setValue("Enchufe");
    await price!.setValue("12,50");
    await click(w, "Guardar");

    expect(api.createCatalogItem).toHaveBeenCalledWith({
      concept: "Enchufe",
      unit: "ud",
      reference_price: "12.50",
      is_material: false,
    });
    expect(w.text()).toContain("Ya tienes un concepto con este nombre.");
  });

  it("cerrar la hoja con datos escritos pide confirmación req('RNF-10')", async () => {
    const w = await mountCatalog();
    await click(w, "Añadir concepto");
    await w.get("[role=dialog] input").setValue("Grifo");
    await click(w, "Cancelar");
    expect(w.text()).toContain("Hay cambios sin guardar.");

    await click(w, "Seguir aquí");
    expect((w.get("[role=dialog] input").element as HTMLInputElement).value).toBe("Grifo");
    await click(w, "Cancelar");
    await click(w, "Descartar cambios");
    expect(w.find("[role=dialog]").exists()).toBe(false);
  });

  it("si no carga, lo dice y deja reintentar req('RNF-10')", async () => {
    api.listCatalogItems.mockResolvedValueOnce({ ok: false, status: 500 });
    const w = await mountCatalog();
    expect(w.text()).toContain("No se ha podido cargar el catálogo.");

    await click(w, "Volver a intentarlo");
    expect(items(w)).toHaveLength(2);
  });
});

describe("CatalogView: vacío por la búsqueda o la vista (docs/11 §13.1)", () => {
  it("deja borrar la búsqueda y salir de los archivados req('RNF-10')", async () => {
    vi.useFakeTimers();
    const w = await mountCatalog();
    api.listCatalogItems.mockResolvedValue(ok({ items: [] }));
    await w.get("input[type=search]").setValue("zócalo");
    await vi.advanceTimersByTimeAsync(400);
    expect(w.text()).toContain("No hay resultados para «zócalo».");
    api.listCatalogItems.mockResolvedValue(ok({ items: [LIGHT] }));
    await button(w, "Borrar la búsqueda")!.trigger("click");
    await vi.advanceTimersByTimeAsync(400);
    expect(items(w)).toHaveLength(1);

    api.listCatalogItems.mockResolvedValue(ok({ items: [] }));
    await click(w, "Archivados");
    api.listCatalogItems.mockResolvedValue(ok({ items: [LIGHT] }));
    await click(w, "Ver el catálogo");
    expect(items(w)).toHaveLength(1);
  });
});

describe("CatalogView: sugerencias del histórico", () => {
  it("sin sugerencias la sección no existe; con ellas sale plegada y con su recuento req('RF-CF-02')", async () => {
    let w = await mountCatalog();
    expect(w.text()).not.toContain("Sugerencias de tu histórico");
    w.unmount();

    api.listCatalogSuggestions.mockResolvedValue(ok({ items: [suggestion()] }));
    w = await mountCatalog();
    expect(w.text()).toContain("Sugerencias de tu histórico (1 sugerencia)");
    expect(rows(w)).toHaveLength(0);
  });

  it("cada una enseña precio, muestras, rango y excluidas; no hay «Añadir todas» req('RN-07')", async () => {
    api.listCatalogSuggestions.mockResolvedValue(
      ok({ items: [suggestion(), suggestion({ concept: "Enchufe doble", excluded_count: 0 })] }),
    );
    const w = await mountCatalog();
    await openSuggestions(w);
    const [first, second] = rows(w).map((r) => money(r.text()));

    expect(first).toContain("320,00 € por ud");
    expect(first).toContain("Mediana de 5 facturas, rango 300,00–350,00 €");
    expect(first).toContain("1 excluida por salirse de lo normal");
    expect(second).not.toContain("excluida");
    expect(w.text()).not.toContain("Añadir todas");
  });

  it("«Añadir» no manda ninguna cifra y lleva el foco a «Editar» del concepto req('RN-02')", async () => {
    const added = catalogItem({ id: "k9", concept: "Cuadro eléctrico", origin: "history" });
    api.listCatalogSuggestions.mockResolvedValue(
      ok({ items: [suggestion(), suggestion({ concept: "Otro" })] }),
    );
    api.acceptCatalogSuggestion.mockResolvedValue(ok(added));
    const w = await mountCatalog();
    await openSuggestions(w);
    api.listCatalogItems.mockResolvedValue(ok({ items: [LIGHT, SOCKET, added] }));
    await rows(w)[0]!.get("[data-action=add]").trigger("click");
    await flushPromises();

    expect(api.acceptCatalogSuggestion).toHaveBeenCalledExactlyOnceWith("Cuadro eléctrico", "ud");
    expect(w.text()).toContain("«Cuadro eléctrico» añadido al catálogo.");
    expect(rows(w)).toHaveLength(1);
    expect(document.activeElement).toBe(w.get('[data-item-id="k9"] [data-action=edit]').element);
  });

  it("si era la última, el foco va al título req('RNF-10')", async () => {
    api.listCatalogSuggestions.mockResolvedValue(ok({ items: [suggestion()] }));
    api.acceptCatalogSuggestion.mockResolvedValue(ok(catalogItem({ id: "k9" })));
    const w = await mountCatalog();
    await openSuggestions(w);
    await rows(w)[0]!.get("[data-action=add]").trigger("click");
    await flushPromises();

    expect(w.text()).not.toContain("Sugerencias de tu histórico");
    expect(document.activeElement).toBe(w.get("h1").element);
  });

  it("si el histórico no trae la unidad, la elige la persona req('RF-CF-02')", async () => {
    api.listCatalogSuggestions.mockResolvedValue(ok({ items: [suggestion({ unit: null })] }));
    api.acceptCatalogSuggestion.mockResolvedValue(ok(catalogItem({ id: "k9" })));
    const w = await mountCatalog();
    await openSuggestions(w);
    expect(rows(w)[0]!.text()).not.toContain(" por ud");
    await rows(w)[0]!.get("select").setValue("h");
    await rows(w)[0]!.get("[data-action=add]").trigger("click");
    await flushPromises();

    expect(api.acceptCatalogSuggestion).toHaveBeenCalledWith("Cuadro eléctrico", "h");
  });

  it("«Descartar» la quita sin hoja, la recuerda en la cuenta y pasa el foco req('RF-CF-02')", async () => {
    api.listCatalogSuggestions.mockResolvedValue(
      ok({ items: [suggestion(), suggestion({ concept: "Otro" })] }),
    );
    const w = await mountCatalog();
    await openSuggestions(w);
    await rows(w)[0]!.get("[data-action=dismiss]").trigger("click");
    await flushPromises();

    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(api.dismissCatalogSuggestion).toHaveBeenCalledExactlyOnceWith("Cuadro eléctrico", "ud");
    expect(rows(w)).toHaveLength(1);
    expect(document.activeElement).toBe(rows(w)[0]!.get("[data-action=dismiss]").element);

    await rows(w)[0]!.get("[data-action=dismiss]").trigger("click");
    await flushPromises();
    expect(document.activeElement).toBe(w.get("h1").element);
  });

  it("si ya no está disponible, lo dice y vuelve a pedirlas req('RN-08')", async () => {
    api.listCatalogSuggestions.mockResolvedValue(
      ok({ items: [suggestion(), suggestion({ concept: "Otro" })] }),
    );
    api.acceptCatalogSuggestion.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.suggestionUnavailable,
    });
    const w = await mountCatalog();
    await openSuggestions(w);
    api.listCatalogSuggestions.mockResolvedValue(ok({ items: [suggestion({ concept: "Otro" })] }));
    await rows(w)[0]!.get("[data-action=add]").trigger("click");
    await flushPromises();

    expect(w.text()).toContain("Esta sugerencia ya no está disponible");
    expect(rows(w)).toHaveLength(1);
  });

  it("con el catálogo vacío salen abiertas y «Ver sugerencias» lleva a ellas req('RF-CF-02')", async () => {
    api.listCatalogItems.mockResolvedValue(ok({ items: [] }));
    api.listCatalogSuggestions.mockResolvedValue(ok({ items: [suggestion()] }));
    const w = await mountCatalog();

    expect(w.text()).toContain("Tu catálogo está vacío");
    expect(rows(w)).toHaveLength(1);
    await click(w, "Ver sugerencias");
    expect(document.activeElement?.textContent).toContain("Sugerencias de tu histórico");
  });

  it("si fallan, se puede reintentar sin perder el catálogo req('RNF-10')", async () => {
    api.listCatalogSuggestions.mockResolvedValueOnce({ ok: false, status: 500 });
    api.listCatalogSuggestions.mockResolvedValue(ok({ items: [suggestion()] }));
    const w = await mountCatalog();
    expect(w.text()).toContain("No se han podido preparar las sugerencias.");
    expect(items(w)).toHaveLength(2);

    await click(w, "Volver a intentarlo");
    expect(w.text()).toContain("Sugerencias de tu histórico (1 sugerencia)");
  });

  it("en solo lectura se ven, pero no se añaden ni se descartan req('RN-12')", async () => {
    api.listCatalogSuggestions.mockResolvedValue(ok({ items: [suggestion()] }));
    useQuotesStore().readOnly = true;
    const w = await mountCatalog();
    await openSuggestions(w);

    expect(rows(w)).toHaveLength(1);
    for (const action of ["add", "dismiss", "edit", "archive"]) {
      expect(w.find(`[data-action=${action}]`).exists()).toBe(false);
    }
    expect(button(w, "Añadir concepto")).toBeUndefined();
  });
});
