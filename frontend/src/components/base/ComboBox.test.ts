import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import ComboBox from "./ComboBox.vue";

const options = [
  { id: "a", label: "Punto de luz", hint: "45,00 € / ud" },
  { id: "b", label: "Enchufe" },
  { id: "c", label: "Interruptor" },
];

function mountCombo(props: Record<string, unknown> = {}) {
  return mount(ComboBox, {
    props: { label: "Concepto", options, resultsLabel: "3 sugerencias", ...props },
    attachTo: document.body,
  });
}

describe("ComboBox", () => {
  it("sigue el patrón ARIA 1.2: combobox, listbox y options req('RNF-10')", async () => {
    const w = mountCombo();
    const input = w.get("input");

    expect(input.attributes("role")).toBe("combobox");
    expect(input.attributes("aria-autocomplete")).toBe("list");
    expect(input.attributes("aria-expanded")).toBe("false");
    expect(input.attributes("aria-controls")).toBe(w.get("[role=listbox]").attributes("id"));

    await input.setValue("p");

    expect(input.attributes("aria-expanded")).toBe("true");
    expect(w.findAll("[role=option]")).toHaveLength(3);
    w.unmount();
  });

  it("la etiqueta visible nombra el campo req('RNF-10')", () => {
    const w = mountCombo();

    expect(w.get("label").attributes("for")).toBe(w.get("input").attributes("id"));
    w.unmount();
  });

  it("las flechas mueven la opción activa con aria-activedescendant e Intro la elige req('RF-PR-01')", async () => {
    const w = mountCombo();
    const input = w.get("input");
    await input.setValue("x");

    await input.trigger("keydown", { key: "ArrowDown" });
    await input.trigger("keydown", { key: "ArrowDown" });

    const options_ = w.findAll("[role=option]");
    expect(input.attributes("aria-activedescendant")).toBe(options_[1]!.attributes("id"));
    expect(options_[1]!.attributes("aria-selected")).toBe("true");

    await input.trigger("keydown", { key: "Enter" });

    expect(w.emitted("select")?.[0]).toEqual([options[1]]);
    expect(input.attributes("aria-expanded")).toBe("false");
    w.unmount();
  });

  it("ArrowUp desde el campo vacío salta a la última opción req('RF-PR-01')", async () => {
    const w = mountCombo();
    const input = w.get("input");

    await input.trigger("keydown", { key: "ArrowUp" });

    expect(input.attributes("aria-activedescendant")).toBe(
      w.findAll("[role=option]")[2]!.attributes("id"),
    );
    w.unmount();
  });

  it("Escape cierra la lista y no se propaga a la hoja que lo contiene req('RNF-10')", async () => {
    const w = mountCombo();
    const input = w.get("input");
    await input.setValue("p");
    const event = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });

    input.element.dispatchEvent(event);
    await w.vm.$nextTick();

    expect(input.attributes("aria-expanded")).toBe("false");
    expect(event.defaultPrevented).toBe(true);
    w.unmount();
  });

  it("Escape con la lista cerrada deja pasar el evento req('RNF-10')", () => {
    const w = mountCombo();
    const event = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });

    w.get("input").element.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(false);
    w.unmount();
  });

  it("Intro sin opción activa no hace nada req('RF-PR-01')", async () => {
    const w = mountCombo();
    const input = w.get("input");
    await input.setValue("p");

    await input.trigger("keydown", { key: "Enter" });

    expect(w.emitted("select")).toBeUndefined();
    w.unmount();
  });

  it("un clic en una opción la elige req('RF-PR-01')", async () => {
    const w = mountCombo();
    await w.get("input").setValue("p");

    await w.findAll("[role=option]")[0]!.trigger("click");

    expect(w.emitted("select")?.[0]).toEqual([options[0]]);
    w.unmount();
  });

  it("anuncia el número de resultados solo con la lista abierta req('RNF-10')", async () => {
    const w = mountCombo();
    expect(w.get("[role=status]").text()).toBe("");

    await w.get("input").setValue("p");

    expect(w.get("[role=status]").text()).toBe("3 sugerencias");
    w.unmount();
  });

  it("enlaza la ayuda y el error con aria-describedby y marca aria-invalid req('RNF-10')", () => {
    const w = mountCombo({ hint: "Ayuda", error: "Falta" });
    const input = w.get("input");

    expect(input.attributes("aria-invalid")).toBe("true");
    expect(input.attributes("aria-describedby")?.split(" ")).toHaveLength(2);
    w.unmount();
  });

  it("sin opciones no se expande aunque se escriba req('RNF-10')", async () => {
    const w = mountCombo({ options: [] });

    await w.get("input").setValue("zzz");

    expect(w.get("input").attributes("aria-expanded")).toBe("false");
    w.unmount();
  });
});
