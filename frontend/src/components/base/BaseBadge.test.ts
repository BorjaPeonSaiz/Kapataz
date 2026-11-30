import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import BaseBadge from "./BaseBadge.vue";

describe("BaseBadge", () => {
  it.each(["neutral", "success", "warning", "danger", "draft"] as const)(
    "el estado %s lleva icono además de texto req('RNF-10')",
    (tone) => {
      const w = mount(BaseBadge, { props: { tone }, slots: { default: "Listo" } });
      expect(w.text()).toBe("Listo");
      expect(w.find("[data-testid='badge-icon']").attributes("aria-hidden")).toBe("true");
    },
  );

  it("en curso muestra un spinner que se detiene con movimiento reducido req('RNF-10')", () => {
    const w = mount(BaseBadge, { props: { tone: "progress" }, slots: { default: "Leyendo" } });
    const spinner = w.find("[data-testid='badge-spinner']");
    expect(spinner.exists()).toBe(true);
    expect(spinner.classes()).toContain("motion-reduce:animate-none");
  });

  it("el borrador se distingue por el borde discontinuo, no solo por el color req('RNF-10')", () => {
    expect(mount(BaseBadge, { props: { tone: "draft" } }).classes()).toContain("border-dashed");
    expect(mount(BaseBadge, { props: { tone: "success" } }).classes()).not.toContain(
      "border-dashed",
    );
  });

  it("usa solo tokens de la paleta req('RNF-10')", () => {
    const w = mount(BaseBadge, { props: { tone: "warning" } });
    expect(w.classes()).toEqual(expect.arrayContaining(["bg-warning-bg", "text-warning"]));
  });
});
