import { afterEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import AmountTable from "@/components/base/AmountTable.vue";

const rows = [
  {
    id: "1",
    description: "Punto de luz",
    quantity: "3.0000",
    unit: "ud",
    unitPrice: "45.00",
    discount: null,
    amount: "135.00",
  },
  {
    id: "2",
    description: "Enchufe",
    quantity: "1",
    unit: "ud",
    unitPrice: null,
    discount: null,
    amount: null,
  },
];

function wide(matches: boolean) {
  vi.stubGlobal("matchMedia", () => ({
    matches,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}
afterEach(() => vi.unstubAllGlobals());

describe("AmountTable", () => {
  it("por debajo de 640 px son tarjetas apiladas con etiquetas visibles req('RNF-10')", () => {
    wide(false);
    const w = mount(AmountTable, { props: { rows, caption: "Líneas" } });

    expect(w.find("table").exists()).toBe(false);
    expect(w.get("ul").attributes("aria-label")).toBe("Líneas");
    expect(w.findAll("li")).toHaveLength(2);
    expect(w.text()).toContain("Punto de luz");
  });

  it("desde 640 px es una tabla real con caption oculto y th scope req('RNF-10')", async () => {
    wide(true);
    const w = mount(AmountTable, { props: { rows, caption: "Líneas del presupuesto" } });
    await w.vm.$nextTick();

    expect(w.get("caption").classes()).toContain("sr-only");
    const heads = w.findAll("thead th");
    expect(heads.length).toBeGreaterThanOrEqual(4);
    expect(heads.every((h) => h.attributes("scope") === "col")).toBe(true);
    expect(w.findAll("tbody th").every((h) => h.attributes("scope") === "row")).toBe(true);
  });

  it("una línea sin importe se ve «—» y se lee «Sin importe» req('RN-06')", async () => {
    wide(true);
    const w = mount(AmountTable, { props: { rows, caption: "x" } });
    await w.vm.$nextTick();

    expect(w.text()).toContain("—");
    expect(w.text()).toContain("Sin importe");
    expect(w.text()).toContain("sin precio");
  });

  it("la columna de descuento solo existe si alguna línea lo tiene req('RF-PR-06')", async () => {
    wide(true);
    const without = mount(AmountTable, { props: { rows, caption: "x" } });
    await without.vm.$nextTick();
    const withDiscount = mount(AmountTable, {
      props: { rows: [{ ...rows[0]!, discount: "10.00" }], caption: "x" },
    });
    await withDiscount.vm.$nextTick();

    expect(without.findAll("thead th")).toHaveLength(4);
    expect(withDiscount.findAll("thead th")).toHaveLength(5);
    expect(withDiscount.text()).toContain("10 %");
  });

  it("pinta el importe tal cual lo da el servidor req('RN-02')", async () => {
    wide(true);
    const w = mount(AmountTable, {
      props: { rows: [{ ...rows[0]!, amount: "777.77" }], caption: "x" },
    });
    await w.vm.$nextTick();

    expect(w.text().replace(/\s/g, " ")).toContain("777,77 €");
  });

  it("el origen del precio va en su ranura bajo cada línea req('RN-06')", () => {
    wide(false);
    const w = mount(AmountTable, {
      props: { rows, caption: "x" },
      slots: { origin: `<template #origin="{ row }"><i>origen {{ row.id }}</i></template>` },
    });

    expect(w.findAll("i").map((i) => i.text())).toEqual(["origen 1", "origen 2"]);
  });

  // jsdom no mide: se fijan las clases que lo evitan, comprobadas en un navegador a 320 px.
  it("un concepto largo sin espacios se parte en la tarjeta req('RNF-09')", () => {
    wide(false);
    const w = mount(AmountTable, { props: { rows, caption: "Líneas" } });
    expect(w.get("li p").classes()).toEqual(expect.arrayContaining(["min-w-0", "break-words"]));
  });

  it("un concepto largo sin espacios se parte en la tabla req('RNF-09')", async () => {
    wide(true);
    const w = mount(AmountTable, { props: { rows, caption: "Líneas" } });
    await w.vm.$nextTick();
    expect(w.get("tbody th").classes()).toContain("[overflow-wrap:anywhere]");
  });
});
