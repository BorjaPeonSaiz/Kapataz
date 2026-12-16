import { describe, expect, it } from "vitest";
import { createAppI18n } from "@/i18n";
import { changedText, excludedText, isUnpriced, originText } from "./origin";
import { source } from "./testing";

const { global: i18n } = createAppI18n();
const t = (key: string, named?: Record<string, unknown>, plural?: number) =>
  plural === undefined ? i18n.t(key, named ?? {}) : i18n.t(key, named ?? {}, plural);

describe("origen del precio (RN-06, RN-07)", () => {
  it("catálogo y precio manual req('RN-06')", () => {
    expect(originText(t, source({ kind: "catalog" }))).toBe("Del catálogo");
    expect(originText(t, source({ kind: "manual" }))).toBe("Precio puesto por ti");
  });

  it("presupuesto parecido cita su número, y sin número no inventa uno req('RN-06')", () => {
    expect(originText(t, source({ kind: "similar_quote", reference_number: "P-2025-0031" }))).toBe(
      "Del presupuesto P-2025-0031",
    );
    expect(originText(t, source({ kind: "similar_quote" }))).toBe("De un presupuesto parecido");
  });

  it("mediana con su rango y pluralización req('RN-07')", () => {
    const base = { kind: "history_median" as const, min: "38.00", max: "52.00" };
    expect(originText(t, source({ ...base, sample_count: 12 }))).toBe(
      "Mediana de 12 facturas, rango 38,00–52,00 €",
    );
    expect(originText(t, source({ ...base, sample_count: 1 }))).toBe(
      "Mediana de 1 factura, rango 38,00–52,00 €",
    );
  });

  it("las excluidas se pluralizan y solo salen en la mediana req('RN-07')", () => {
    const median = source({ kind: "history_median", sample_count: 5, excluded_count: 1 });
    expect(excludedText(t, median)).toBe("1 excluida por salirse de lo normal");
    expect(excludedText(t, { ...median, excluded_count: 3 })).toBe(
      "3 excluidas por salirse de lo normal",
    );
    expect(excludedText(t, source({ kind: "catalog", excluded_count: 2 }))).toBe("");
  });

  it("sin precio: ninguna muestra, o 1 o 2 que no bastan req('RN-07')", () => {
    expect(originText(t, source({ kind: "none", sample_count: 0 }))).toBe(
      "Sin precio: no hay datos de este trabajo",
    );
    // Sin saber las muestras, o con suficientes (precio borrado), no se afirma nada más.
    expect(originText(t, source({ kind: "none" }))).toBe("Sin precio");
    expect(originText(t, source({ kind: "none", sample_count: 3 }))).toBe("Sin precio");
    expect(originText(t, source({ kind: "none", sample_count: 2 }))).toBe(
      "Sin precio: 2 muestras, faltan para proponerlo",
    );
    expect(originText(t, source({ kind: "none", sample_count: 1 }))).toBe(
      "Sin precio: 1 muestra, faltan para proponerlo",
    );
    expect(isUnpriced(source({ kind: "none" }))).toBe(true);
    expect(isUnpriced(source({ kind: "catalog" }))).toBe(false);
  });

  it("«Cambiado por ti» conserva el origen y el precio anteriores req('RN-06')", () => {
    const text = changedText(t, {
      unit_price: "45.00",
      price_source: source({ kind: "catalog" }),
    });

    expect(text.replace(/\s/g, " ")).toBe("Cambiado por ti. Antes: Del catálogo, 45,00 €");
  });
});
