import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";

const api = vi.hoisted(() => ({
  saveQuoteDraft: vi.fn(),
  getQuote: vi.fn(),
  quoteAction: vi.fn(),
  duplicateQuote: vi.fn(),
  getPriceProposal: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const catalogApi = vi.hoisted(() => ({
  listCatalogItems: vi.fn(),
  createCatalogItem: vi.fn(),
  updateCatalogItem: vi.fn(),
}));
vi.mock("@/features/catalog/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/catalog/api")>()),
  ...catalogApi,
}));
const customersApi = vi.hoisted(() => ({ searchCustomers: vi.fn() }));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  ...customersApi,
}));

import type { Quote, QuoteDraftBody } from "./api";
import QuoteEditor from "./QuoteEditor.vue";
import { catalogItem, line, quote, QUOTE_ID, source, testRouter, totals, version } from "./testing";

let wrapper: VueWrapper | null = null;
const ok = (data: Quote): ApiResult<Quote> => ({ ok: true, data });
const fail = (over: Record<string, unknown>) => ({ ok: false, status: 409, ...over });
const settle = async () => {
  await vi.advanceTimersByTimeAsync(0);
  await nextTick();
};
const money = (s: string) => s.replace(/\s/g, " ");

/** Servidor falso: devuelve importes propios (nunca cantidad × precio). */
function echo(current: Quote, body: QuoteDraftBody): Quote {
  return quote({
    ...current,
    lock_version: body.lock_version + 1,
    current_version: version({
      ...current.current_version,
      lines: (body.lines ?? []).map((l, i) =>
        line({
          id: l.id ?? `new-${i}`,
          description: l.description,
          quantity: l.quantity,
          unit: l.unit ?? null,
          unit_price: l.unit_price ?? null,
          amount: l.unit_price ? "999.00" : null,
        }),
      ),
    }),
  });
}

async function mountEditor(q: Quote = quote(), path = `/presupuestos/${QUOTE_ID}`) {
  const router = testRouter([
    {
      path: "/presupuestos/:id",
      name: "quote",
      component: defineComponent({
        setup: () => () => h(QuoteEditor, { quote: q, onRefresh: refresh }),
      }),
    },
  ]);
  await router.push(path);
  wrapper = mount(RouterView, {
    global: { plugins: [router] },
    attachTo: document.body,
  });
  await settle();
  return { w: wrapper, router };
}
const refresh = vi.fn();

const lineCard = (w: VueWrapper, i = 0) => w.findAll("[data-testid=quote-line]")[i]!;
const buttonByText = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text() === text)!;
const labelled = (w: VueWrapper, label: string) =>
  w.findAll("label").find((l) => l.text().startsWith(label))!;

beforeEach(() => {
  setActivePinia(createPinia());
  vi.useFakeTimers();
  vi.clearAllMocks();
  api.saveQuoteDraft.mockImplementation(async (_id: string, body: QuoteDraftBody) =>
    ok(echo(quote(), body)),
  );
  api.getPriceProposal.mockResolvedValue({ ok: true, data: { usual: null } });
  catalogApi.listCatalogItems.mockResolvedValue({
    ok: true,
    data: {
      items: [
        catalogItem(),
        catalogItem({ id: "k2", concept: "Enchufe", reference_price: "12.50" }),
      ],
    },
  });
  customersApi.searchCustomers.mockResolvedValue({ ok: true, data: { items: [] } });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("QuoteEditor: cabecera y estado", () => {
  it("muestra el número en el h1, el chip Borrador y el estado de guardado req('RF-PR-02')", async () => {
    const { w } = await mountEditor();

    expect(w.findAll("h1")).toHaveLength(1);
    expect(w.get("h1").text()).toBe("P-2026-0015");
    expect(w.text()).toContain("Borrador");
    expect(w.get("[data-testid=save-status]").text()).toBe("Guardado");
    expect(w.text()).not.toContain("sin número definitivo");
    expect(w.text()).not.toContain("Guardar borrador");
  });

  it("no hay ninguna acción de eliminar un presupuesto req('RF-PR-04')", async () => {
    const { w } = await mountEditor();
    await w.get("button[aria-haspopup=menu]").trigger("click");

    const labels = w.findAll("button, a").map((e) => e.text().toLowerCase());
    expect(labels.some((l) => l.includes("eliminar") || l.includes("borrar presupuesto"))).toBe(
      false,
    );
    expect(w.findAll("[role=menuitem]").map((i) => i.text())).toEqual(["Duplicar"]);
  });

  it("el cliente es solo texto: no hay campo para cambiarlo req('RF-PR-01')", async () => {
    const { w } = await mountEditor();

    expect(w.get("[data-testid=customer-name]").text()).toBe("Ana Gil");
    expect(w.text()).toContain("Para otro cliente, duplica el presupuesto.");
    expect(w.find("[data-testid=customer-name]").element.tagName).toBe("P");
  });

  it("abre «Datos» cuando falta algo y lo pliega si está completo req('RF-PR-02')", async () => {
    const incomplete = await mountEditor();
    expect(incomplete.w.find("[data-testid=quote-data]").exists()).toBe(true);
    wrapper?.unmount();

    const complete = await mountEditor(
      quote({
        current_version: version({
          recipient_type: "private",
          dwelling_over_two_years: true,
          missing_send_data: [],
        }),
      }),
    );
    expect(complete.w.find("[data-testid=quote-data]").exists()).toBe(false);
  });
});

describe("QuoteEditor: datos", () => {
  it("CA-FA-15: el destinatario es un fieldset con cuatro opciones y legend req('RF-PR-02') req('RF-FA-05')", async () => {
    const { w } = await mountEditor();

    const fieldset = w.get("fieldset[data-field=recipient_type]");
    expect(fieldset.get("legend").text()).toBe("Para quién es la obra");
    const radios = fieldset.findAll<HTMLInputElement>("input[type=radio]");
    expect(radios.map((r) => r.element.value)).toEqual([
      "private",
      "community",
      "rented_dwelling",
      "business",
    ]);
    expect(w.text()).toContain("Persona que usa la vivienda para vivir");
    expect(w.text()).toContain("Dueño de una vivienda alquilada");
  });

  it("CA-FA-15: la pregunta de la vivienda sale con Particular, Comunidad y vivienda alquilada, y se oculta con Empresa req('RF-PR-02')", async () => {
    const { w } = await mountEditor();
    const dwelling = () => w.find("fieldset[data-field=dwelling_over_two_years]").exists();
    expect(dwelling()).toBe(false);

    const radios = w.findAll("input[name=recipient]");
    for (const i of [0, 1, 2]) {
      await radios[i]!.setValue(true);
      expect(dwelling()).toBe(true);
    }
    await radios[3]!.setValue(true);
    expect(dwelling()).toBe(false);
  });

  it("elegir destinatario guarda enseguida, sin esperar req('RF-PR-02')", async () => {
    const { w } = await mountEditor();

    await w.findAll("input[name=recipient]")[0]!.setValue(true);
    await settle();

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
    expect(api.saveQuoteDraft.mock.calls[0]![1]).toMatchObject({ recipient_type: "private" });
  });

  it("escribir el asunto guarda al salir del campo req('RF-PR-02')", async () => {
    const { w } = await mountEditor();
    const input = labelled(w, "Asunto").element.parentElement!.querySelector("input")!;

    input.value = "Reforma de baño";
    input.dispatchEvent(new Event("input"));
    input.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    await settle();

    expect(api.saveQuoteDraft.mock.calls[0]![1]).toMatchObject({ subject: "Reforma de baño" });
  });

  it("los días de validez fuera de 1 a 365 dan un error enlazado req('RF-PR-02')", async () => {
    const { w } = await mountEditor();
    const wrapperEl = w.get("[data-field=validityDays]");
    const input = wrapperEl.get("input");

    await input.setValue("400");
    await input.trigger("focusout");

    expect(input.attributes("aria-invalid")).toBe("true");
    expect(wrapperEl.text()).toContain("Pon un número de días de 1 a 365.");
    expect(input.attributes("aria-describedby")).toBeTruthy();
    expect(api.saveQuoteDraft).not.toHaveBeenCalled();
  });
});

describe("QuoteEditor: líneas", () => {
  it("cada línea muestra concepto, cantidad × precio, importe del servidor y origen sin pulsar req('RN-06')", async () => {
    const { w } = await mountEditor();
    const card = lineCard(w);

    expect(card.get("h3").text()).toBe("Punto de luz");
    expect(money(card.text())).toContain("3 ud × 45,00 €");
    expect(money(card.get("[data-testid=line-amount]").text())).toBe("135,00 €");
    expect(card.get("[data-testid=price-origin]").text()).toBe("Precio puesto por ti");
  });

  it("el nombre accesible de la línea incluye el origen del precio req('RN-06')", async () => {
    const { w } = await mountEditor();
    const card = lineCard(w);

    const ids = card.attributes("aria-labelledby")!.split(" ");
    expect(ids).toHaveLength(2);
    const names = ids.map((id) => document.getElementById(id)?.textContent?.trim());
    expect(names[0]).toBe("Punto de luz");
    expect(names[1]).toBe("Precio puesto por ti");
  });

  it("«Editar» despliega los campos con etiqueta visible y teclado numérico req('RF-PR-01')", async () => {
    const { w } = await mountEditor();
    expect(w.find("[data-testid=line-fields]").exists()).toBe(false);

    await buttonByText(w, "Editar").trigger("click");

    const fields = w.get("[data-testid=line-fields]");
    const labels = fields.findAll("label").map((l) => l.text());
    for (const text of [
      "Concepto",
      "Cantidad",
      "Unidad",
      "Precio sin IVA",
      "Descuento (%)",
      "Es material",
    ]) {
      expect(labels).toContain(text);
    }
    for (const field of ["quantity", "unitPrice", "discount"]) {
      expect(fields.get(`[data-field=${field}] input`).attributes("inputmode")).toBe("decimal");
    }
    expect(fields.find("[data-field=unit] select").exists()).toBe(true);
    // «No se instala» está bajo «Más opciones».
    expect(fields.text()).not.toContain("No se instala");
    await buttonByText(w, "Más opciones").trigger("click");
    expect(fields.text()).toContain("No se instala (se vende suelto)");
  });

  it("solo hay una línea abierta a la vez req('RF-PR-01')", async () => {
    const { w } = await mountEditor(
      quote({
        current_version: version({
          lines: [line({ id: "a", description: "A" }), line({ id: "b", description: "B" })],
        }),
      }),
    );
    const edit = (i: number) => lineCard(w, i).findAll("button")[0]!;

    await edit(0).trigger("click");
    expect(w.findAll("[data-testid=line-fields]")).toHaveLength(1);
    await edit(1).trigger("click");

    expect(w.findAll("[data-testid=line-fields]")).toHaveLength(1);
    expect(lineCard(w, 1).find("[data-testid=line-fields]").exists()).toBe(true);
  });

  it("«Añadir línea» crea una línea desplegada con el foco en Concepto req('RF-PR-01')", async () => {
    const { w } = await mountEditor();

    await buttonByText(w, "+ Añadir línea").trigger("click");
    await settle();

    expect(w.findAll("[data-testid=quote-line]")).toHaveLength(2);
    const card = lineCard(w, 1);
    expect(card.find("[data-testid=line-fields]").exists()).toBe(true);
    expect(document.activeElement).toBe(card.get("[data-field=description] input").element);
  });

  it("los números aceptan coma, y un texto da su mensaje y aria-invalid req('RF-PR-01')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Editar").trigger("click");
    const quantity = w.get("[data-field=quantity]");

    await quantity.get("input").setValue("abc");
    await quantity.get("input").trigger("focusout");

    expect(quantity.get("input").attributes("aria-invalid")).toBe("true");
    expect(quantity.text()).toContain("Escribe solo números. Por ejemplo: 12,50.");
    expect(api.saveQuoteDraft).not.toHaveBeenCalled();

    await quantity.get("input").setValue("2,5");
    await quantity.get("input").trigger("focusout");
    await settle();

    expect(quantity.get("input").attributes("aria-invalid")).toBeUndefined();
    expect(api.saveQuoteDraft.mock.calls[0]![1].lines[0]).toMatchObject({ quantity: "2.5" });
  });

  it("cantidad 0, precio negativo y descuento mayor que 100 rechazan con su mensaje req('RF-PR-01')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Editar").trigger("click");
    const cases: [string, string, string][] = [
      ["quantity", "0", "Pon una cantidad mayor que 0."],
      ["unitPrice", "-3", "El precio no puede ser negativo."],
      ["discount", "120", "El descuento va de 0 a 100 %."],
    ];

    for (const [field, value, message] of cases) {
      const input = w.get(`[data-field=${field}] input`);
      await input.setValue(value);
      await input.trigger("focusout");
      expect(w.get(`[data-field=${field}]`).text()).toContain(message);
    }
  });

  it("CA-PR-14: «Guardar» con errores pone el foco en el primer campo erróneo req('RF-PR-01')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Editar").trigger("click");
    await w.get("[data-field=quantity] input").setValue("x");
    await w.get("[data-field=quantity] input").trigger("focusout");
    await settle();
    expect(w.get("[data-testid=save-status]").text()).toBe("Sin guardar: hay datos que revisar.");

    await buttonByText(w, "Guardar").trigger("click");
    await settle();

    expect(document.activeElement).toBe(w.get("[data-field=quantity] input").element);
    expect(api.saveQuoteDraft).not.toHaveBeenCalled();
  });

  it("el importe de la línea es el del servidor, no cantidad × precio req('RN-02')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Editar").trigger("click");
    const price = w.get("[data-field=unitPrice] input");

    await price.setValue("10");
    await price.trigger("focusout");
    // Mientras llega la respuesta, el importe sigue siendo el anterior y se atenúa.
    expect(money(w.get("[data-testid=line-amount]").text())).toBe("135,00 €");
    expect(w.get("[data-testid=line-amount]").classes()).toContain("opacity-60");
    await settle();

    expect(money(w.get("[data-testid=line-amount]").text())).toBe("999,00 €");
    expect(w.get("[data-testid=line-amount]").classes()).not.toContain("opacity-60");
  });

  it("quitar no pide hoja, avisa con «Deshacer» y lleva el foco a «Añadir línea» req('RF-PR-01')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Editar").trigger("click");

    await buttonByText(w, "Quitar").trigger("click");
    await settle();

    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(w.findAll("[data-testid=quote-line]")).toHaveLength(0);
    expect(w.text()).toContain("Línea «Punto de luz» quitada.");
    expect(document.activeElement?.textContent?.trim()).toBe("+ Añadir línea");

    await buttonByText(w, "Deshacer").trigger("click");
    expect(w.findAll("[data-testid=quote-line]")).toHaveLength(1);
    expect(w.text()).not.toContain("quitada");
  });

  it("quitar una línea lleva el foco a la siguiente req('RF-PR-01')", async () => {
    const { w } = await mountEditor(
      quote({
        current_version: version({
          lines: [line({ id: "a", description: "A" }), line({ id: "b", description: "B" })],
        }),
      }),
    );
    await lineCard(w, 0).findAll("button")[0]!.trigger("click");

    await buttonByText(w, "Quitar").trigger("click");
    await settle();

    expect(document.activeElement).toBe(lineCard(w, 0).findAll("button")[0]!.element);
    expect(lineCard(w, 0).get("h3").text()).toBe("B");
  });

  it("subir y bajar reordenan sin arrastrar, deshabilitados en los extremos req('RF-PR-01')", async () => {
    const { w } = await mountEditor(
      quote({
        current_version: version({
          lines: [line({ id: "a", description: "A" }), line({ id: "b", description: "B" })],
        }),
      }),
    );
    await lineCard(w, 0).findAll("button")[0]!.trigger("click");
    expect(buttonByText(w, "Subir").attributes("aria-disabled")).toBe("true");

    await buttonByText(w, "Bajar").trigger("click");
    await settle();

    expect(w.findAll("[data-testid=quote-line] h3").map((h) => h.text())).toEqual(["B", "A"]);
    expect(api.saveQuoteDraft.mock.calls.at(-1)![1].lines.map((l: { id: string }) => l.id)).toEqual(
      ["b", "a"],
    );
  });

  it("una línea sin precio muestra (!) , «—» y «Poner precio» lleva el foco al precio req('RN-06')", async () => {
    // La línea nunca trae sus muestras: se preguntan al servidor.
    api.getPriceProposal.mockResolvedValue({ ok: true, data: { usual: { sample_count: 2 } } });
    const { w } = await mountEditor(
      quote({
        current_version: version({
          lines: [
            line({
              unit_price: null,
              amount: null,
              price_source: source({ kind: "none" }),
            }),
          ],
        }),
      }),
    );
    const card = lineCard(w);

    expect(card.get("[data-testid=price-origin]").text()).toBe(
      "Sin precio: 2 muestras, faltan para proponerlo",
    );
    expect(card.get("[data-icon=warning]").attributes("aria-hidden")).toBe("true");
    expect(card.get("[data-testid=line-amount]").text()).toContain("—");

    await buttonByText(w, "Poner precio").trigger("click");
    await settle();

    expect(document.activeElement).toBe(w.get("[data-field=unitPrice] input").element);
  });

  it("el rastro «Cambiado por ti. Antes: …» sale tras cambiar un precio propuesto req('RN-06')", async () => {
    const { w } = await mountEditor(
      quote({
        current_version: version({
          lines: [
            line({
              replaced_proposal: { unit_price: "45.00", price_source: source({ kind: "catalog" }) },
            }),
          ],
        }),
      }),
    );

    expect(money(lineCard(w).get("[data-testid=price-origin]").text())).toBe(
      "Cambiado por ti. Antes: Del catálogo, 45,00 €",
    );
  });
});

describe("QuoteEditor: concepto con sugerencias del catálogo", () => {
  async function openConcept() {
    const ctx = await mountEditor();
    await buttonByText(ctx.w, "Editar").trigger("click");
    const input = ctx.w.get("[data-field=description] input");
    return { ...ctx, input };
  }

  it("es un combobox ARIA con las sugerencias «Concepto · precio / unidad» req('RF-CF-02')", async () => {
    const { w, input } = await openConcept();

    expect(input.attributes("role")).toBe("combobox");
    expect(input.attributes("aria-autocomplete")).toBe("list");
    await input.setValue("enc");

    const options = w.findAll("[role=option]").map((o) => money(o.text()));
    expect(options).toEqual(["Enchufe · 12,50 € / ud"]);
    expect(w.get("[data-field=description] [role=status]").text()).toBe("1 sugerencia");
  });

  it("con flechas e Intro rellena concepto, unidad, precio y material y pasa a la cantidad req('RF-CF-02')", async () => {
    const { w, input } = await openConcept();
    await input.setValue("enc");

    await input.trigger("keydown", { key: "ArrowDown" });
    await input.trigger("keydown", { key: "Enter" });
    await settle();

    expect((input.element as HTMLInputElement).value).toBe("Enchufe");
    expect((w.get("[data-field=unitPrice] input").element as HTMLInputElement).value).toBe("12,50");
    expect(document.activeElement).toBe(w.get("[data-field=quantity] input").element);
    // La línea nueva cita el concepto y se guarda con su id.
    expect(api.saveQuoteDraft.mock.calls.at(-1)![1].lines[0]).toMatchObject({
      catalog_item_id: "k2",
    });
  });

  it("Escape cierra la lista sin cerrar nada más req('RNF-10')", async () => {
    const { w, input } = await openConcept();
    await input.setValue("p");
    expect(input.attributes("aria-expanded")).toBe("true");

    await input.trigger("keydown", { key: "Escape" });

    expect(input.attributes("aria-expanded")).toBe("false");
    expect(w.find("[data-testid=line-fields]").exists()).toBe(true);
  });

  it("se puede escribir un concepto libre sin elegir ninguna sugerencia req('RF-CF-02')", async () => {
    const { w, input } = await openConcept();

    await input.setValue("Rozas en pared");
    await input.trigger("blur");
    await settle();

    expect(w.findAll("[role=option]")).toHaveLength(0);
    expect(api.saveQuoteDraft.mock.calls.at(-1)![1].lines[0]).toMatchObject({
      description: "Rozas en pared",
    });
    expect(api.saveQuoteDraft.mock.calls.at(-1)![1].lines[0]).not.toHaveProperty("catalog_item_id");
  });
});

describe("QuoteEditor: guardar en el catálogo", () => {
  it("aparece en una línea con concepto, unidad y precio que no es del catálogo req('RF-CF-02')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Editar").trigger("click");

    expect(w.findAll("button").some((b) => b.text() === "Guardar en el catálogo")).toBe(true);
  });

  it("no aparece si la línea ya viene del catálogo req('RF-CF-02')", async () => {
    const { w } = await mountEditor(
      quote({
        current_version: version({ lines: [line({ price_source: source({ kind: "catalog" }) })] }),
      }),
    );
    await buttonByText(w, "Editar").trigger("click");

    expect(w.findAll("button").some((b) => b.text() === "Guardar en el catálogo")).toBe(false);
  });

  it("abre una hoja con los datos de la línea y, al guardar, la línea cita el concepto nuevo req('RF-CF-02')", async () => {
    catalogApi.createCatalogItem.mockResolvedValue({
      ok: true,
      data: catalogItem({ id: "k9", concept: "Rozas", reference_price: "30.00" }),
    });
    const { w } = await mountEditor(
      quote({
        current_version: version({ lines: [line({ description: "Rozas", unit_price: "30.00" })] }),
      }),
    );
    await buttonByText(w, "Editar").trigger("click");

    await buttonByText(w, "Guardar en el catálogo").trigger("click");
    const dialog = w.get("[role=dialog]");
    expect((dialog.get("input[type=text]").element as HTMLInputElement).value).toBe("Rozas");
    await dialog
      .findAll("button")
      .find((b) => b.text() === "Guardar")!
      .trigger("click");
    await settle();

    expect(catalogApi.createCatalogItem).toHaveBeenCalledWith({
      concept: "Rozas",
      unit: "ud",
      reference_price: "30.00",
      is_material: false,
    });
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(api.saveQuoteDraft.mock.calls.at(-1)![1].lines[0]).toMatchObject({
      catalog_item_id: "k9",
    });
    expect(w.get("[data-testid=live]").text()).toBe("Guardado en el catálogo.");
  });

  it("si ya existe ese concepto ofrece actualizar el precio, guardar aparte o volver req('RF-CF-02')", async () => {
    catalogApi.updateCatalogItem.mockResolvedValue({
      ok: true,
      data: catalogItem({ reference_price: "50.00" }),
    });
    const { w } = await mountEditor(
      quote({
        current_version: version({
          lines: [
            line({
              description: "Punto de luz",
              unit: "m",
              is_material: true,
              unit_price: "50.00",
            }),
          ],
        }),
      }),
    );
    await buttonByText(w, "Editar").trigger("click");
    await buttonByText(w, "Guardar en el catálogo").trigger("click");
    const dialog = () => w.get("[role=dialog]");

    await dialog()
      .findAll("button")
      .find((b) => b.text() === "Guardar")!
      .trigger("click");

    expect(money(dialog().text())).toContain(
      "Ya tienes «Punto de luz» en el catálogo a 45,00 €. ¿Quieres actualizar su precio a 50,00 €?",
    );
    const labels = dialog()
      .findAll("button")
      .map((b) => b.text());
    expect(labels).toEqual(["Volver", "Guardar como concepto aparte", "Actualizar el precio"]);

    await dialog()
      .findAll("button")
      .find((b) => b.text() === "Actualizar el precio")!
      .trigger("click");
    await settle();

    expect(catalogApi.updateCatalogItem).toHaveBeenCalledWith(
      "k1111111-1111-4111-8111-111111111111",
      {
        concept: "Punto de luz",
        unit: "ud",
        reference_price: "50.00",
        is_material: false,
      },
    );
    expect(w.get("[data-testid=live]").text()).toBe("Precio actualizado en el catálogo.");
  });

  it("«Guardar como concepto aparte» pide otro nombre req('RF-CF-02')", async () => {
    const { w } = await mountEditor(
      quote({ current_version: version({ lines: [line({ description: "Punto de luz" })] }) }),
    );
    await buttonByText(w, "Editar").trigger("click");
    await buttonByText(w, "Guardar en el catálogo").trigger("click");
    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Guardar")!
      .trigger("click");

    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Guardar como concepto aparte")!
      .trigger("click");

    expect(w.get("[role=dialog]").text()).toContain(
      "Ya tienes un concepto con este nombre. Elige otro o edita el que hay.",
    );
    expect(catalogApi.updateCatalogItem).not.toHaveBeenCalled();
  });

  it("«Volver» cierra la hoja sin guardar nada req('RF-CF-02')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Editar").trigger("click");
    await buttonByText(w, "Guardar en el catálogo").trigger("click");

    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Volver")!
      .trigger("click");

    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(catalogApi.createCatalogItem).not.toHaveBeenCalled();
  });
});

describe("QuoteEditor: totales y barra", () => {
  it("sin destinatario dice «IVA pendiente» y «Total sin IVA», también en la barra req('RN-F-13')", async () => {
    const { w } = await mountEditor();

    expect(w.text()).toContain("IVA pendiente");
    const bar = w.get("[data-testid=sticky-bar]");
    expect(bar.text()).toContain("Total sin IVA");
    expect(money(bar.text())).toContain("135,00 €");
    expect(bar.get("a").text()).toBe("Vista previa");
    expect(bar.get("a").attributes("href")).toBe(`/presupuestos/${QUOTE_ID}/pdf`);
  });

  it("«Completar» del aviso lleva el foco al destinatario req('RF-PR-06')", async () => {
    const { w } = await mountEditor();

    await buttonByText(w, "Completar").trigger("click");
    await settle();

    expect(document.activeElement).toBe(w.get("input[name=recipient]").element);
  });

  it("con el IVA resuelto muestra el total y no «Total sin IVA» req('RN-F-13')", async () => {
    const { w } = await mountEditor(
      quote({
        current_version: version({
          recipient_type: "private",
          dwelling_over_two_years: true,
          missing_send_data: [],
          totals: totals({
            vat_status: "resolved",
            vat_pending_reason: null,
            works_rate: "10.00",
            breakdown: [{ rate: "10.00", base: "135.00", amount: "13.50" }],
            total: "148.50",
          }),
        }),
      }),
    );

    expect(w.get("[data-testid=sticky-bar]").text()).not.toContain("sin IVA");
    expect(money(w.get("[data-testid=sticky-bar]").text())).toContain("148,50 €");
  });
});

describe("QuoteEditor: «Guardar»", () => {
  it("CA-PR-14: está siempre, guarda sin esperar y lo confirma en el botón req('RF-PR-02')", async () => {
    const { w } = await mountEditor();
    const button = w.get("[data-testid=save-draft]");
    expect(button.text()).toBe("Guardar");
    expect(w.findAll("[data-testid=save-draft]")).toHaveLength(1);

    await w.get("[data-field=subject] input").setValue("Reforma de baño");
    await button.trigger("click");
    await settle();
    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
    expect(button.text()).toBe("Guardado");
    expect(w.get("[data-testid=save-result]").text()).toBe("Guardado");

    await vi.advanceTimersByTimeAsync(3000);
    expect(button.text()).toBe("Guardar");
    expect(w.get("[data-testid=save-result]").text()).toBe("");
  });

  it("CA-PR-14: sin nada pendiente confirma sin volver a guardar, y al escribir deja de decirlo req('RF-PR-02')", async () => {
    const { w } = await mountEditor();
    const button = w.get("[data-testid=save-draft]");
    await button.trigger("click");
    await settle();
    expect(api.saveQuoteDraft).not.toHaveBeenCalled();
    expect(button.text()).toBe("Guardado");

    await w.get("[data-field=subject] input").setValue("x");
    expect(button.text()).toBe("Guardar");
  });

  it("CA-PR-14: guarda también lo escrito durante un guardado automático req('RF-PR-02')", async () => {
    let release!: () => void;
    api.saveQuoteDraft.mockImplementationOnce(
      (_id: string, body: QuoteDraftBody) =>
        new Promise((resolve) => (release = () => resolve(ok(echo(quote(), body))))),
    );
    const { w } = await mountEditor();
    const input = w.get("[data-field=subject] input");
    await input.setValue("uno");
    await input.trigger("focusout");
    await settle();
    await input.setValue("dos");
    await w.get("[data-testid=save-draft]").trigger("click");
    release();
    await settle();

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(2);
    expect(api.saveQuoteDraft.mock.calls[1]![1].subject).toBe("dos");
    expect(w.get("[data-testid=save-draft]").text()).toBe("Guardado");
  });

  it("el motivo de no guardar se anuncia y sigue ahí mientras los reintentos fallan req('RF-PR-02') req('RNF-10')", async () => {
    api.saveQuoteDraft.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w } = await mountEditor();
    await w.get("[data-field=subject] input").setValue("x");
    await w.get("[data-testid=save-draft]").trigger("click");
    await settle();
    expect(w.get("[data-testid=save-result]").text()).toContain("no hay conexión");

    await vi.advanceTimersByTimeAsync(5000);
    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(2);
    expect(w.get("[data-testid=save-problem]").text()).toContain("no hay conexión");

    api.saveQuoteDraft.mockImplementation(async (_id: string, body: QuoteDraftBody) =>
      ok(echo(quote(), body)),
    );
    await vi.advanceTimersByTimeAsync(15_000);
    expect(w.find("[data-testid=save-problem]").exists()).toBe(false);
  });

  it("con un conflicto se queda, apagado req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteModified }));
    const { w } = await mountEditor();
    await w.get("[data-field=subject] input").setValue("x");
    await w.get("[data-testid=save-draft]").trigger("click");
    await settle();
    expect(w.get("[data-testid=save-draft]").attributes("aria-disabled")).toBe("true");
    expect(w.get("[data-testid=save-problem]").text()).toBe(
      "Este presupuesto ha cambiado en otro sitio",
    );
  });
});

describe("QuoteEditor: datos que faltan", () => {
  it("con ?faltan=1 muestra la lista, y cada «Completar» lleva al campo req('RF-PR-06')", async () => {
    const q = quote({
      current_version: version({
        missing_send_data: [
          { field: "recipient_type", line_id: null },
          { field: "line_price", line_id: line().id },
        ],
        lines: [line({ unit_price: null, amount: null })],
      }),
    });
    const { w } = await mountEditor(q, `/presupuestos/${QUOTE_ID}?faltan=1`);

    const panel = w.get("[data-testid=missing-panel]");
    expect(panel.text()).toContain("Falta esto para poder enviarlo");
    expect(panel.findAll("li")).toHaveLength(2);

    await panel.findAll("li")[1]!.get("button").trigger("click");
    await settle();

    expect(document.activeElement).toBe(w.get("[data-field=unitPrice] input").element);
  });

  it("sin ?faltan no se enseña el panel todavía req('RF-PR-06')", async () => {
    const { w } = await mountEditor();

    expect(w.find("[data-testid=missing-panel]").exists()).toBe(false);
  });

  it("el panel se retira cuando el servidor deja de listar faltas req('RF-PR-06')", async () => {
    const { w } = await mountEditor(quote(), `/presupuestos/${QUOTE_ID}?faltan=1`);
    expect(w.find("[data-testid=missing-panel]").exists()).toBe(true);
    api.saveQuoteDraft.mockImplementation(async (_id: string, body: QuoteDraftBody) =>
      ok(
        echo(
          quote({ current_version: version({ missing_send_data: [], recipient_type: "private" }) }),
          body,
        ),
      ),
    );

    await w.findAll("input[name=recipient]")[0]!.setValue(true);
    await settle();

    expect(w.find("[data-testid=missing-panel]").exists()).toBe(false);
  });

  it("?campo= y ?linea= abren el campo pedido req('RF-PR-06')", async () => {
    const byField = await mountEditor(quote(), `/presupuestos/${QUOTE_ID}?campo=recipient_type`);
    expect(document.activeElement).toBe(byField.w.get("input[name=recipient]").element);
    wrapper?.unmount();

    const byLine = await mountEditor(quote(), `/presupuestos/${QUOTE_ID}?linea=${line().id}`);
    expect(document.activeElement).toBe(byLine.w.get("[data-field=unitPrice] input").element);
  });
});

describe("QuoteEditor: conflicto de edición", () => {
  async function conflict() {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteModified }));
    const ctx = await mountEditor();
    await ctx.w.get("[data-field=subject] input").setValue("Mi asunto");
    await ctx.w.get("[data-field=subject] input").trigger("focusout");
    await settle();
    return ctx;
  }

  it("sale una banda role=alert con «Cargar lo último» y el editor pasa a solo lectura req('RF-PR-02')", async () => {
    const { w } = await conflict();

    const alert = w
      .findAll("[role=alert]")
      .find((a) => a.text().includes("ha cambiado en otro sitio"))!;
    expect(alert.text()).toContain("Tus últimos cambios no se han guardado.");
    expect(buttonByText(w, "Cargar lo último").exists()).toBe(true);
    expect(w.get("[data-field=subject] input").attributes("readonly")).toBeDefined();
    expect(w.get("[data-field=subject] input").attributes("disabled")).toBeUndefined();
    expect(w.findAll("button").some((b) => b.text() === "+ Añadir línea")).toBe(false);
    expect(w.get("[data-testid=save-status]").text()).toBe(
      "Este presupuesto ha cambiado en otro sitio",
    );
  });

  it("«Cargar lo último» recarga, enseña «Lo que habías escrito» y devuelve el foco al título req('RF-PR-02')", async () => {
    const { w } = await conflict();
    api.getQuote.mockResolvedValue(
      ok(quote({ lock_version: 5, current_version: version({ subject: "Del otro sitio" }) })),
    );

    await buttonByText(w, "Cargar lo último").trigger("click");
    await settle();

    expect(
      w.findAll("[role=alert]").some((a) => a.text().includes("ha cambiado en otro sitio")),
    ).toBe(false);
    expect((w.get("[data-field=subject] input").element as HTMLInputElement).value).toBe(
      "Del otro sitio",
    );
    const mine = w.get("section.rounded-md");
    expect(mine.text()).toContain("Lo que habías escrito");
    expect(mine.text()).toContain("Asunto: Mi asunto");
    expect(document.activeElement).toBe(w.get("h1").element);

    await buttonByText(w, "Ya lo he revisado").trigger("click");
    expect(w.text()).not.toContain("Lo que habías escrito");
  });

  it("presupuesto-no-editable ofrece «Crear versión nueva» y «Ver el presupuesto» req('RF-PR-04')", async () => {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteNotEditable }));
    const { w } = await mountEditor();
    await w.get("[data-field=subject] input").setValue("x");
    await w.get("[data-field=subject] input").trigger("focusout");
    await settle();

    expect(w.text()).toContain("Este presupuesto ya está enviado");
    expect(w.text()).toContain(
      "Ya está enviado, así que no se puede editar. Puedes crear una versión nueva.",
    );

    await buttonByText(w, "Ver el presupuesto").trigger("click");
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("«Crear versión nueva» vuelve a leer para tener el lock_version actual y pide la versión req('RF-PR-04')", async () => {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteNotEditable }));
    const { w } = await mountEditor();
    await w.get("[data-field=subject] input").setValue("x");
    await w.get("[data-field=subject] input").trigger("focusout");
    await settle();
    api.getQuote.mockResolvedValue(ok(quote({ lock_version: 8 })));
    api.quoteAction.mockResolvedValue(ok(quote({ lock_version: 9 })));

    await buttonByText(w, "Crear versión nueva").trigger("click");
    await settle();

    expect(api.quoteAction).toHaveBeenCalledWith(QUOTE_ID, "revise", 8);
    expect(refresh).toHaveBeenCalled();
  });
});

describe("QuoteEditor: sin conexión", () => {
  it("conserva lo escrito, avisa y deja «Guardar» para reintentarlo req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    const { w } = await mountEditor();
    const input = w.get("[data-field=subject] input");

    await input.setValue("sin red");
    await input.trigger("focusout");
    await settle();

    expect(w.get("[data-testid=save-status]").text()).toBe(
      "Sin guardar: no hay conexión. Se guardará al volver.",
    );
    expect((input.element as HTMLInputElement).value).toBe("sin red");

    // «Guardar» lo reintenta, y si sigue sin poder dice por qué junto al botón.
    api.saveQuoteDraft.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    await buttonByText(w, "Guardar").trigger("click");
    await settle();
    expect(w.get("[data-testid=save-problem]").text()).toContain("Sin guardar: no hay conexión.");
    expect(w.get("[data-testid=save-draft]").text()).toBe("Guardar");

    await buttonByText(w, "Guardar").trigger("click");
    await settle();
    expect(w.get("[data-testid=save-status]").text()).toBe("Guardado");
    expect(w.find("[data-testid=save-problem]").exists()).toBe(false);
  });

  it("un error del servidor sale como alerta con «Volver a intentarlo» req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValueOnce({ ok: false, status: 500, type: PROBLEM.internal });
    const { w } = await mountEditor();
    const input = w.get("[data-field=subject] input");

    await input.setValue("x");
    await input.trigger("focusout");
    await settle();

    const alert = w
      .findAll("[role=alert]")
      .find((a) => a.text().includes("No se ha podido guardar."))!;
    expect(alert.exists()).toBe(true);
    await alert.get("button").trigger("click");
    await settle();
    expect(w.get("[data-testid=save-status]").text()).toBe("Guardado");
  });
});

describe("QuoteEditor: salir con cambios sin guardar", () => {
  it("con todo guardado se sale sin hoja req('RF-PR-02')", async () => {
    const { router } = await mountEditor();

    await router.push("/presupuestos");
    await settle();

    expect(router.currentRoute.value.name).toBe("quotes");
    expect(document.querySelector("[role=dialog]")).toBeNull();
  });

  it("con algo sin guardar pregunta; «Seguir aquí» tiene el foco y se queda req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w, router } = await mountEditor();
    const input = w.get("[data-field=subject] input");
    await input.setValue("pendiente");
    await input.trigger("focusout");
    await settle();

    const leaving = router.push("/presupuestos");
    await settle();

    const dialog = w.get("[role=dialog]");
    expect(dialog.text()).toContain("Hay cambios sin guardar");
    expect(document.activeElement?.textContent?.trim()).toBe("Seguir aquí");
    await dialog
      .findAll("button")
      .find((b) => b.text() === "Seguir aquí")!
      .trigger("click");
    await leaving;

    expect(router.currentRoute.value.name).toBe("quote");
    expect(w.find("[role=dialog]").exists()).toBe(false);
  });

  it("«Salir sin guardar» deja salir req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w, router } = await mountEditor();
    const input = w.get("[data-field=subject] input");
    await input.setValue("pendiente");
    await input.trigger("focusout");
    await settle();

    const leaving = router.push("/presupuestos");
    await settle();
    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Salir sin guardar")!
      .trigger("click");
    await leaving;

    expect(router.currentRoute.value.name).toBe("quotes");
  });

  it("antes de preguntar intenta guardar lo pendiente y, si lo logra, sale sin hoja req('RF-PR-02')", async () => {
    const { w, router } = await mountEditor();
    await w.get("[data-field=subject] input").setValue("escrito justo ahora");

    await router.push("/presupuestos");
    await settle();

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
    expect(router.currentRoute.value.name).toBe("quotes");
  });
});

describe("QuoteEditor: menú Más, duplicar y versión nueva", () => {
  const newVersion = () =>
    quote({
      status: "sent",
      in_force_version: 1,
      has_unsent_version: true,
      lock_version: 4,
      current_version: version({ version: 2 }),
      versions: [
        {
          version: 2,
          state: "draft",
          created_at: "2026-12-10T10:00:00Z",
          sent_at: null,
          valid_until: null,
          base: "135.00",
          total: null,
        },
        {
          version: 1,
          state: "sent",
          created_at: "2026-12-01T10:00:00Z",
          sent_at: "2026-12-02T09:00:00Z",
          valid_until: "2027-01-01",
          base: "100.00",
          total: "121.00",
        },
      ],
    });

  it("en un borrador de primera versión «Más» solo ofrece Duplicar req('RF-PR-04')", async () => {
    const { w } = await mountEditor();
    await w.get("button[aria-haspopup=menu]").trigger("click");

    expect(w.findAll("[role=menuitem]").map((i) => i.text())).toEqual(["Duplicar"]);
  });

  it("en una versión nueva ofrece además descartarla y enseña el banner req('RF-PR-04')", async () => {
    const { w } = await mountEditor(newVersion());

    expect(w.text()).toContain(
      "Versión 2, en borrador. La versión 1 sigue enviada y no cambia hasta que envíes esta.",
    );
    await w.get("button[aria-haspopup=menu]").trigger("click");
    expect(w.findAll("[role=menuitem]").map((i) => i.text())).toEqual([
      "Duplicar",
      "Descartar la versión nueva",
    ]);
  });

  it("descartar abre una hoja de peligro con el foco en «Volver»; confirmar descarta y abre la ficha req('RF-PR-04')", async () => {
    api.quoteAction.mockResolvedValue(ok(quote()));
    const { w, router } = await mountEditor(newVersion());
    await w.get("button[aria-haspopup=menu]").trigger("click");

    await w.findAll("[role=menuitem]")[1]!.trigger("click");
    await settle();

    const dialog = w.get("[role=dialog]");
    expect(dialog.text()).toContain("¿Descartar la versión nueva?");
    expect(dialog.text()).toContain(
      "Se descarta la versión 2 y lo que has escrito en ella. Se vuelve a la versión 1, que sigue enviada. No se puede deshacer.",
    );
    expect(document.activeElement?.textContent?.trim()).toBe("Volver");
    const confirm = dialog
      .findAll("button")
      .find((b) => b.text() === "Descartar la versión nueva")!;
    expect(confirm.classes()).toContain("bg-danger");

    await confirm.trigger("click");
    await settle();

    expect(api.quoteAction).toHaveBeenCalledWith(QUOTE_ID, "discard-version", 4);
    expect(router.currentRoute.value.name).toBe("quote");
    expect(router.currentRoute.value.query.aviso).toBe("descartada");
  });

  it("«Volver» y Escape de la hoja no descartan nada y devuelven el foco al botón Más req('RF-PR-04')", async () => {
    const { w } = await mountEditor(newVersion());
    const more = w.get("button[aria-haspopup=menu]");
    await more.trigger("click");
    await w.findAll("[role=menuitem]")[1]!.trigger("click");
    await settle();

    await w.get("[role=dialog]").trigger("keydown", { key: "Escape" });
    await settle();

    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(api.quoteAction).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(more.element);
  });

  it("Duplicar abre la hoja con el cliente preseleccionado req('RF-PR-04')", async () => {
    const { w } = await mountEditor();
    await w.get("button[aria-haspopup=menu]").trigger("click");

    await w.get("[role=menuitem]").trigger("click");
    await settle();

    const dialog = w.get("[role=dialog]");
    expect(dialog.text()).toContain("Duplicar presupuesto");
    expect((dialog.get("input").element as HTMLInputElement).value).toBe("Ana Gil");
  });

  it("«Crear copia» duplica y abre el editor de la copia con el aviso req('RF-PR-04')", async () => {
    api.duplicateQuote.mockResolvedValue(ok(quote({ id: "copia-1", number: "P-2026-0016" })));
    const { w, router } = await mountEditor();
    await w.get("button[aria-haspopup=menu]").trigger("click");
    await w.get("[role=menuitem]").trigger("click");
    await settle();

    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Crear copia")!
      .trigger("click");
    await settle();

    expect(api.duplicateQuote).toHaveBeenCalledWith(QUOTE_ID, undefined);
    expect(router.currentRoute.value.params.id).toBe("copia-1");
    expect(router.currentRoute.value.query.copia).toBe("P-2026-0015");
  });

  it("la copia muestra el aviso con el número del original req('RF-PR-04')", async () => {
    const { w } = await mountEditor(quote(), `/presupuestos/${QUOTE_ID}?copia=P-2026-0010`);

    expect(w.text()).toContain(
      "Copia del presupuesto P-2026-0010. Los precios salen de ese presupuesto: revísalos, y la validez, antes de enviarlo.",
    );
  });

  it("incluye el historial de versiones cuando hay más de una req('RF-PR-04')", async () => {
    const { w } = await mountEditor(newVersion());

    expect(w.get("[data-testid=versions]").findAll("li")).toHaveLength(2);
  });
});

describe("QuoteEditor: accesibilidad básica", () => {
  it("un único h1, estado de guardado en una región status y otra región educada para avisos req('RNF-10')", async () => {
    const { w } = await mountEditor();

    expect(w.findAll("h1")).toHaveLength(1);
    const regions = w.findAll("[role=status]");
    expect(regions.some((r) => r.attributes("data-testid") === "save-status")).toBe(true);
    expect(w.get("[data-testid=live]").attributes("aria-live")).toBe("polite");
    // El estado de guardado no interrumpe: no es una región viva.
    expect(w.get("[data-testid=save-status]").attributes("aria-live")).toBe("off");
  });

  it("los controles principales miden 44 px como mínimo req('RNF-10')", async () => {
    const { w } = await mountEditor();

    for (const b of w.findAll("button, a")) {
      const classes = b.classes();
      const tall = classes.some((c) => ["min-h-11", "min-h-12", "min-h-14"].includes(c));
      // Los enlaces en línea del texto y los de ayuda de otros componentes quedan fuera.
      if (b.element.closest("[data-testid=price-origin]")) continue;
      expect(tall, b.text()).toBe(true);
    }
  });

  it("el botón primario de la pantalla es «Vista previa» y solo hay uno req('RNF-10')", async () => {
    const { w } = await mountEditor();

    const primaries = w
      .findAll("a, button")
      .filter((e) => e.classes().includes("bg-primary") && !e.element.closest(".hidden"));
    expect(primaries.map((p) => p.text())).toEqual(["Vista previa"]);
  });
});

describe("QuoteEditor: precio propuesto por el servidor", () => {
  const unpriced = (over = {}) =>
    quote({
      current_version: version({
        lines: [line({ unit_price: null, amount: null, price_source: source(), ...over })],
      }),
    });
  const samples = (n: number) =>
    api.getPriceProposal.mockResolvedValue({ ok: true, data: { usual: { sample_count: n } } });

  it("al salir del concepto pide el precio y enseña la mediana con su rango req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockImplementation(async (_id: string, body: QuoteDraftBody) => {
      const next = echo(quote(), body);
      next.current_version.lines = (body.lines ?? []).map((l) =>
        line({
          id: "n1",
          description: l.description,
          unit_price: l.use_proposal ? "45.00" : (l.unit_price ?? null),
          amount: "999.00",
          price_source: source({
            kind: "history_median",
            sample_count: 12,
            min: "38.00",
            max: "52.00",
            excluded_count: 1,
          }),
        }),
      );
      return ok(next);
    });
    const { w } = await mountEditor(quote({ current_version: version({ lines: [] }) }));
    await buttonByText(w, "+ Añadir línea").trigger("click");
    await settle();
    const concept = lineCard(w).get("[data-field=description] input");
    await concept.setValue("Punto de luz");
    await concept.trigger("blur");
    await settle();
    await settle();

    const card = lineCard(w);
    const price = card.get("[data-field=unitPrice] input").element as HTMLInputElement;
    expect(price.value).toBe("45,00");
    expect(card.get("[data-testid=price-origin]").text()).toContain(
      "Mediana de 12 facturas, rango 38,00–52,00 €",
    );
    expect(card.get("[data-testid=price-origin]").text()).toContain("1 excluida");
  });

  it.each([
    [0, "Sin precio: no hay datos de este trabajo"],
    [2, "Sin precio: 2 muestras, faltan para proponerlo"],
    [7, "Sin precio"],
  ])("sin precio y con %i muestras lo dice req('RN-07')", async (n, text) => {
    samples(n);
    const { w } = await mountEditor(unpriced());
    await settle();

    expect(api.getPriceProposal).toHaveBeenCalledExactlyOnceWith("Punto de luz", "ud");
    expect(lineCard(w).get("[data-testid=price-origin]").text()).toBe(text);
  });

  it("si no se pueden consultar las muestras, dice solo «Sin precio» req('RN-07')", async () => {
    api.getPriceProposal.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w } = await mountEditor(unpriced());
    await settle();

    expect(lineCard(w).get("[data-testid=price-origin]").text()).toBe("Sin precio");
    expect(w.find("[role=alert]").exists()).toBe(false);
  });
});
