import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import MissingDataPanel from "./MissingDataPanel.vue";

const lines = [{ id: "l-1", description: "Enchufe en cocina" }];

describe("MissingDataPanel", () => {
  it("lista cada dato que falta con «Completar» y avisa de que no se ha enviado nada req('RF-PR-06')", () => {
    const w = mount(MissingDataPanel, {
      props: {
        lines,
        missing: [
          { field: "recipient_type", line_id: null },
          { field: "line_price", line_id: "l-1" },
        ],
      },
    });

    const items = w.findAll("li");
    expect(items).toHaveLength(2);
    expect(items[0]!.text()).toContain("Para quién es la obra");
    expect(items[1]!.text()).toContain("El precio de «Enchufe en cocina»");
    expect(w.text()).toContain("Falta esto para poder enviarlo");
    expect(w.text()).toContain("No se ha enviado nada.");
    expect(w.get("section").attributes("role")).toBe("alert");
    expect(w.findAll("button").every((b) => b.text().startsWith("Completar"))).toBe(true);
  });

  it("el texto sale del código del campo, nunca del servidor req('RF-PR-06')", () => {
    const w = mount(MissingDataPanel, {
      props: {
        lines,
        missing: [
          { field: "lines", line_id: null },
          { field: "dwelling_over_two_years", line_id: null },
          { field: "issuer", line_id: null },
          { field: "campo_nuevo", line_id: "texto del servidor" },
        ],
      },
    });
    const items = w.findAll("li").map((li) => li.text());

    expect(items[0]).toContain("Al menos una línea");
    expect(items[1]).toContain("Si la vivienda se terminó hace más de 2 años");
    expect(items[2]).toContain("Tus datos, en «Mis datos»");
    expect(items[3]).toContain("Falta un dato: revisa el presupuesto.");
    expect(w.text()).not.toContain("texto del servidor");
  });

  it("«Completar» emite el punto que se quiere completar req('RF-PR-06')", async () => {
    const item = { field: "line_price", line_id: "l-1" };
    const w = mount(MissingDataPanel, { props: { lines, missing: [item] } });

    await w.get("button").trigger("click");

    expect(w.emitted("complete")?.[0]).toEqual([item]);
  });

  it("sin faltas el panel desaparece, no queda esperando un tiempo req('RF-PR-06')", async () => {
    const w = mount(MissingDataPanel, {
      props: { lines, missing: [{ field: "lines", line_id: null }] },
    });
    expect(w.find("section").exists()).toBe(true);

    await w.setProps({ missing: [] });

    expect(w.find("section").exists()).toBe(false);
  });

  it("una línea sin concepto no inventa su nombre req('RF-PR-06')", () => {
    const w = mount(MissingDataPanel, {
      props: {
        lines: [{ id: "l-2", description: "  " }],
        missing: [{ field: "line_price", line_id: "l-2" }],
      },
    });

    expect(w.text()).toContain("El precio de una línea sin concepto");
  });
});
