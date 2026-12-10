import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import BaseDisclosure from "./BaseDisclosure.vue";

const mountIt = (open = false) =>
  mount(BaseDisclosure, {
    props: { label: "Cómo lo he calculado", modelValue: open },
    slots: { default: "<p data-testid='contenido'>Detalle</p>" },
  });

describe("BaseDisclosure", () => {
  it("CA-CH-28: plegado, el contenido no está en el DOM y el botón lo dice req('RNF-10')", () => {
    const w = mountIt();
    const button = w.get("button");
    expect(button.attributes("aria-expanded")).toBe("false");
    expect(button.attributes("aria-controls")).toBeUndefined();
    expect(w.find("[data-testid='contenido']").exists()).toBe(false);
  });

  it("al abrir muestra el contenido, enlaza la región y no cambia el texto del botón req('RNF-10')", async () => {
    const w = mountIt();
    await w.get("button").trigger("click");
    expect(w.emitted("update:modelValue")).toEqual([[true]]);
    await w.setProps({ modelValue: true });
    const button = w.get("button");
    expect(button.attributes("aria-expanded")).toBe("true");
    expect(button.text()).toBe("Cómo lo he calculado");
    const region = w.get("[data-testid='contenido']").element.parentElement!;
    expect(button.attributes("aria-controls")).toBe(region.id);
  });

  it("CA-CH-34: el chevron gira abierto y no tiene transición con movimiento reducido req('RNF-10')", async () => {
    const w = mountIt();
    const chevron = w.get("svg");
    expect(chevron.attributes("aria-hidden")).toBe("true");
    expect(chevron.classes()).toContain("motion-reduce:transition-none");
    expect(chevron.classes()).not.toContain("rotate-180");
    await w.setProps({ modelValue: true });
    expect(w.get("svg").classes()).toContain("rotate-180");
  });

  it("el botón mide al menos 44 px y tiene anillo de foco req('RNF-10')", () => {
    const classes = mountIt().get("button").classes();
    expect(classes).toContain("min-h-11");
    expect(classes).toContain("focus-ring");
  });
});
