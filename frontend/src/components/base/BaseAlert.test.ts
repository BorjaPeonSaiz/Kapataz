import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import BaseAlert from "./BaseAlert.vue";

describe("BaseAlert", () => {
  it("el error se anuncia con role=alert req('RNF-10')", () => {
    const w = mount(BaseAlert, { props: { tone: "danger", title: "No se ha podido leer" } });
    expect(w.attributes("role")).toBe("alert");
  });

  it.each(["info", "success", "warning"] as const)(
    "%s se anuncia con calma, con role=status req('RNF-10')",
    (tone) => {
      expect(mount(BaseAlert, { props: { tone, title: "Aviso" } }).attributes("role")).toBe(
        "status",
      );
    },
  );

  it("un error persistente y silencioso usa role=status req('RNF-10')", () => {
    const w = mount(BaseAlert, { props: { tone: "danger", quiet: true, title: "Aviso" } });
    expect(w.attributes("role")).toBe("status");
  });

  it("muestra título, texto y acciones; el icono es decorativo req('RNF-10')", () => {
    const w = mount(BaseAlert, {
      props: { title: "Revisa el total" },
      slots: { default: "No cuadra con las líneas.", actions: "<button>Ver campo</button>" },
    });
    expect(w.text()).toContain("Revisa el total");
    expect(w.text()).toContain("No cuadra con las líneas.");
    expect(w.find("button").exists()).toBe(true);
    expect(w.find("svg").attributes("aria-hidden")).toBe("true");
  });

  it.each(["info", "success", "warning", "danger"] as const)(
    "el icono de %s deja ver su signo, no un círculo macizo req('RNF-10')",
    (tone) => {
      const path = mount(BaseAlert, { props: { tone, title: "Aviso" } }).get("svg path");
      expect(path.attributes("fill-rule")).toBe("evenodd");
    },
  );

  it("sin texto ni acciones no deja huecos vacíos req('RNF-10')", () => {
    const w = mount(BaseAlert, { props: { title: "Hecho" } });
    expect(w.find(".text-sm").exists()).toBe(false);
    expect(w.find(".flex-wrap").exists()).toBe(false);
  });

  it("el tono por defecto es informativo req('RNF-10')", () => {
    expect(mount(BaseAlert, { props: { title: "x" } }).classes()).toContain("bg-info-bg");
  });

  it("descartable: botón de 44 px con nombre accesible que emite close req('RF-UC-01')", async () => {
    const w = mount(BaseAlert, {
      props: { title: "Aviso", dismissible: true, dismissLabel: "Cerrar el aviso de uso" },
    });
    const button = w.get("button");
    expect(button.attributes("aria-label")).toBe("Cerrar el aviso de uso");
    expect(button.classes()).toEqual(expect.arrayContaining(["min-h-11", "min-w-11"]));
    expect(button.get("svg").attributes("aria-hidden")).toBe("true");
    await button.trigger("click");
    expect(w.emitted("close")).toHaveLength(1);
  });

  it("sin dismissible no hay botón de cerrar req('RNF-10')", () => {
    expect(
      mount(BaseAlert, { props: { title: "x" } })
        .find("button")
        .exists(),
    ).toBe(false);
  });
});
