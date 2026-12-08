import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import ChatCalculation from "./ChatCalculation.vue";
import { entity, step } from "./testing";

const customer = entity({ kind: "customer", number: null, issue_date: null, customer_name: "Ana" });

describe("«Cómo lo he calculado»", () => {
  it("CA-CH-28: plegado y sin contenido; sin pasos no hay botón req('RF-CO-07')", () => {
    const w = mount(ChatCalculation, { props: { steps: [step()] } });
    expect(w.get("button").attributes("aria-expanded")).toBe("false");
    expect(w.find("ol").exists()).toBe(false);
    expect(
      mount(ChatCalculation, { props: { steps: [] } })
        .find("button")
        .exists(),
    ).toBe(false);
  });

  it("CA-CH-29: abierto, lista ordenada con nombre llano, parámetros y resultados req('RF-CO-07')", async () => {
    const w = mount(ChatCalculation, {
      props: {
        steps: [
          step({
            arguments: { cliente_id: customer, desde: "2026-01-01", hasta: "2026-03-31" },
            row_count: 12,
          }),
          step({ tool: "listar_facturas", row_count: 0 }),
        ],
      },
    });
    await w.get("button").trigger("click");
    expect(w.text()).toContain(
      "Las cifras las calcula Kapataz con tus datos; la IA solo las explica.",
    );
    const items = w.findAll("ol > li");
    expect(items).toHaveLength(2);
    expect(items[0]!.get("p").text()).toBe("Total facturado");
    expect(items[0]!.findAll("dt").map((d) => d.text())).toEqual(["cliente", "periodo"]);
    expect(items[0]!.findAll("dd").map((d) => d.text())).toEqual(["Ana", "1 ene – 31 mar 2026"]);
    expect(items[0]!.text()).toContain("12 resultados");
    expect(items[1]!.text()).toContain("Sin resultados");
    expect(w.get("button").text()).toBe("Cómo lo he calculado");
  });

  it("CA-CH-02/32: ni el nombre técnico ni el HTML escrito por el usuario llegan al DOM req('RF-CO-07')", async () => {
    const w = mount(ChatCalculation, {
      props: {
        steps: [step({ tool: "precio_habitual", arguments: { concepto: "<b>azulejo</b>" } })],
      },
    });
    await w.get("button").trigger("click");
    expect(w.html()).not.toContain("precio_habitual");
    expect(w.find("b").exists()).toBe(false);
    expect(w.text()).toContain("«<b>azulejo</b>»");
  });

  it("CA-CH-38: los valores largos se parten req('RNF-10')", async () => {
    const w = mount(ChatCalculation, {
      props: { steps: [step({ tool: "buscar_clientes", arguments: { texto: "Y".repeat(150) } })] },
    });
    await w.get("button").trigger("click");
    expect(w.get("dd").classes()).toContain("break-words");
  });
});
