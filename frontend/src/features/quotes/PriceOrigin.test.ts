import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import PriceOrigin from "./PriceOrigin.vue";
import { source, testRouter } from "./testing";

async function render(props: InstanceType<typeof Object> & Record<string, unknown>) {
  const router = testRouter();
  await router.push("/presupuestos");
  return mount(PriceOrigin, { props: props as never, global: { plugins: [router] } });
}

describe("PriceOrigin", () => {
  it("la mediana muestra el rango y las excluidas en la misma fila req('RN-07')", async () => {
    const w = await render({
      source: source({
        kind: "history_median",
        sample_count: 12,
        min: "38.00",
        max: "52.00",
        excluded_count: 1,
      }),
    });

    expect(w.text()).toContain("Mediana de 12 facturas, rango 38,00–52,00 €");
    expect(w.text()).toContain("1 excluida por salirse de lo normal");
    expect(w.get("svg").attributes("aria-hidden")).toBe("true");
    expect(w.get("svg").attributes("data-icon")).toBe("info");
  });

  it("sin precio lleva el icono de aviso y color de aviso, no solo color req('RNF-10')", async () => {
    const w = await render({ source: source({ kind: "none", sample_count: 2 }) });

    expect(w.text()).toBe("Sin precio: 2 muestras, faltan para proponerlo");
    expect(w.get("svg").attributes("data-icon")).toBe("warning");
    expect(w.classes()).toContain("text-warning");
  });

  it("el precio puesto por ti no lleva icono req('RN-06')", async () => {
    const w = await render({ source: source({ kind: "manual" }) });

    expect(w.text()).toBe("Precio puesto por ti");
    expect(w.find("svg").exists()).toBe(false);
  });

  it("un presupuesto de la app es un enlace a su vista req('RN-06')", async () => {
    const w = await render({
      source: source({
        kind: "similar_quote",
        reference_kind: "quote",
        reference_id: "q-9",
        reference_number: "P-2025-0031",
      }),
    });

    const a = w.get("a");
    expect(a.text()).toBe("Del presupuesto P-2025-0031");
    expect(a.attributes("href")).toBe("/presupuestos/q-9");
  });

  it("una referencia sin vista (factura emitida) se cita sin enlace req('RN-06')", async () => {
    const w = await render({
      source: source({
        kind: "similar_quote",
        reference_kind: "catalog_item",
        reference_id: "k-1",
        reference_number: "F-2026-0001",
      }),
    });

    expect(w.find("a").exists()).toBe(false);
    expect(w.text()).toBe("Del presupuesto F-2026-0001");
  });

  it("tras cambiar el precio a mano conserva el rastro «Cambiado por ti. Antes: …» req('RN-06')", async () => {
    const w = await render({
      source: source({ kind: "manual" }),
      replaced: { unit_price: "45.00", price_source: source({ kind: "catalog" }) },
    });

    expect(w.text().replace(/\s/g, " ")).toBe("Cambiado por ti. Antes: Del catálogo, 45,00 €");
    expect(w.attributes("data-kind")).toBe("changed");
  });
});
