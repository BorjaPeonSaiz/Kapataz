import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { nextTick } from "vue";
import ConfirmSheet from "./ConfirmSheet.vue";

const props = { title: "Quitar", confirmLabel: "Sí", cancelLabel: "No" };

describe("ConfirmSheet", () => {
  it("es un diálogo modal con el foco inicial en la acción segura req('RNF-10')", async () => {
    const w = mount(ConfirmSheet, { props, attachTo: document.body });
    await nextTick();
    await nextTick();

    const dialog = w.get('[role="dialog"]');
    expect(dialog.attributes("aria-modal")).toBe("true");
    expect(dialog.attributes("aria-labelledby")).toBe("sheet-title");
    expect(document.activeElement?.textContent?.trim()).toBe("No");
    w.unmount();
  });

  it("confirmar, cancelar y la acción intermedia emiten cada uno lo suyo req('RF-IN-07')", async () => {
    const w = mount(ConfirmSheet, { props: { ...props, extraLabel: "Guardar" } });
    const click = (label: string) =>
      w
        .findAll("button")
        .find((b) => b.text() === label)!
        .trigger("click");

    await click("Sí");
    await click("No");
    await click("Guardar");

    expect(w.emitted("confirm")).toHaveLength(1);
    expect(w.emitted("cancel")).toHaveLength(1);
    expect(w.emitted("extra")).toHaveLength(1);
  });

  it("Escape cancela req('RNF-10')", async () => {
    const w = mount(ConfirmSheet, { props });

    await w.trigger("keydown", { key: "Escape" });

    expect(w.emitted("cancel")).toHaveLength(1);
  });

  it("sin acción intermedia ni texto no pinta de más req('RF-IN-07')", () => {
    const w = mount(ConfirmSheet, { props });

    expect(w.findAll("button")).toHaveLength(2);
    expect(w.find("p").exists()).toBe(false);
  });
});
