import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import QuoteTotals from "./QuoteTotals.vue";
import { totals } from "./testing";

const resolved = (over = {}) =>
  totals({
    vat_status: "resolved",
    vat_pending_reason: null,
    works_rate: "10.00",
    breakdown: [{ rate: "10.00", base: "135.00", amount: "13.50" }],
    tax: "13.50",
    total: "148.50",
    ...over,
  });

const mountTotals = (props: Record<string, unknown>) =>
  mount(QuoteTotals, { props: props as never });

describe("QuoteTotals", () => {
  it("muestra base, una fila de IVA y el total que manda el servidor req('RN-02')", () => {
    const w = mountTotals({ totals: resolved() });
    const text = w.text().replace(/\s/g, " ");

    expect(text).toContain("Base135,00 €");
    expect(text).toContain("IVA 10 %13,50 €");
    expect(w.get("[data-testid=total]").text().replace(/\s/g, " ")).toBe("148,50 €");
    expect(w.text()).toContain("IVA de la obra: 10 %");
  });

  it("no calcula: si el servidor dice otra cosa que base + cuota, se pinta lo del servidor req('RN-02')", () => {
    const w = mountTotals({ totals: resolved({ total: "999.99", tax: "1.00" }) });

    expect(w.get("[data-testid=total]").text().replace(/\s/g, " ")).toBe("999,99 €");
  });

  it("con dos tipos, una fila por tipo con su base y el aviso de las dos facturas req('RN-F-13')", () => {
    const w = mountTotals({
      totals: resolved({
        breakdown: [
          { rate: "10.00", base: "8000.00", amount: "800.00" },
          { rate: "21.00", base: "1200.00", amount: "252.00" },
        ],
        total: "10252.00",
      }),
    });
    const text = w.text().replace(/\s/g, " ");

    // lib/format agrupa miles desde cinco cifras: «8000,00 €» y «10.252,00 €».
    expect(text).toContain("IVA 10 % sobre 8000,00 €800,00 €");
    expect(text).toContain("IVA 21 % sobre 1200,00 €252,00 €");
    expect(text).toContain("se generarán 2 facturas");
  });

  it("con el IVA pendiente dice «Total sin IVA» y nunca «Total» req('RN-F-13')", () => {
    const w = mountTotals({ totals: totals(), completable: true });
    const labels = w.findAll("dt").map((d) => d.text());

    expect(labels).toContain("IVA pendiente");
    expect(labels).toContain("Total sin IVA");
    expect(labels).not.toContain("Total");
    expect(w.get("[data-testid=total]").text().replace(/\s/g, " ")).toBe("135,00 €");
    expect(w.text()).toContain("Falta indicar para quién es la obra");
  });

  it("«Completar» emite el campo que falta según el motivo req('RF-PR-06')", async () => {
    const recipient = mountTotals({ totals: totals(), completable: true });
    await recipient.get("button").trigger("click");
    expect(recipient.emitted("complete")?.[0]).toEqual(["recipient_type"]);

    const dwelling = mountTotals({
      totals: totals({ vat_pending_reason: "dwelling" }),
      completable: true,
    });
    await dwelling.get("button").trigger("click");
    expect(dwelling.emitted("complete")?.[0]).toEqual(["dwelling_over_two_years"]);
  });

  it("en la ficha de solo lectura no hay «Completar» req('RF-PR-04')", () => {
    const w = mountTotals({ totals: totals() });

    expect(w.find("button").exists()).toBe(false);
  });

  it("no hay selector de tipo de IVA y «¿Por qué?» explica el 10 % req('RN-F-13')", async () => {
    const w = mountTotals({ totals: resolved() });

    expect(w.find("select").exists()).toBe(false);
    expect(w.find("input").exists()).toBe(false);
    await w.get("button").trigger("click");
    expect(w.text()).toContain("Esta obra puede ir al 10 %");
  });

  it("al 21 % por el material explica el motivo req('RN-F-13')", async () => {
    const w = mountTotals({
      totals: resolved({
        works_rate: "21.00",
        rate_reasons: ["material_over_limit"],
        breakdown: [{ rate: "21.00", base: "135.00", amount: "28.35" }],
        material_share_pct: "52.00",
      }),
    });

    await w
      .findAll("button")
      .find((b) => b.text() === "¿Por qué?")!
      .trigger("click");

    expect(w.text()).toContain("El material pasa del 40 % de la base");
    expect(w.text()).toContain("El material es el 52 % de la base: toda la obra va al 21 %.");
  });

  it("cerca del límite avisa con el porcentaje del servidor req('RN-F-13')", () => {
    const w = mountTotals({
      totals: resolved({ material_near_limit: true, material_share_pct: "36.00" }),
    });

    expect(w.text()).toContain(
      "El material es el 36 % de la base. Si pasa del 40 %, toda la obra irá al 21 %.",
    );
  });

  it("mientras calcula atenúa los importes y lo dice req('RN-02')", () => {
    const w = mountTotals({ totals: resolved(), calculating: true });

    expect(w.attributes("aria-busy")).toBe("true");
    expect(w.get("dl").classes()).toContain("opacity-60");
    expect(w.text()).toContain("Calculando…");
  });

  it("las filas de totales no son una región viva req('RNF-10')", () => {
    const w = mountTotals({ totals: resolved() });

    expect(w.find("[aria-live]").exists()).toBe(false);
    expect(w.find("[role=status]").exists()).toBe(false);
  });

  it("cuenta las líneas sin precio req('RN-06')", () => {
    const w = mountTotals({ totals: resolved({ unpriced_lines: 2 }) });

    expect(w.text()).toContain("2 líneas sin precio");
  });
});
