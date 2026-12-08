import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import ChatBubble from "./ChatBubble.vue";

describe("ChatBubble", () => {
  it("burbuja del usuario, a la derecha y con fondo surface-alt req('RNF-10')", () => {
    const w = mount(ChatBubble, { props: { role: "user" }, slots: { default: "Hola" } });
    expect(w.classes()).toContain("justify-end");
    expect(w.get("[data-role]").classes()).toContain("bg-surface-alt");
    expect(w.text()).toBe("Hola");
  });

  it("burbuja del asistente, a la izquierda y con borde req('RNF-10')", () => {
    const w = mount(ChatBubble, { props: { role: "assistant" }, slots: { default: "Hola" } });
    expect(w.classes()).toContain("justify-start");
    expect(w.get("[data-role]").classes()).toContain("bg-surface");
    expect(w.get("[data-role]").classes()).toContain("border");
  });

  it("escribiendo: tres puntos decorativos y texto accesible req('RNF-10')", () => {
    const w = mount(ChatBubble, { props: { role: "assistant", typing: true } });
    expect(w.findAll("[aria-hidden='true']")).toHaveLength(3);
    expect(w.get(".sr-only").text()).toBe("El asistente está escribiendo");
  });

  it("respuesta fallida: borde danger req('RNF-10')", () => {
    const w = mount(ChatBubble, {
      props: { role: "assistant", failed: true },
      slots: { default: "x" },
    });
    expect(w.get("[data-role]").classes()).toContain("border-danger");
  });

  it("actividad: frase con icono decorativo, sin los tres puntos, y manda sobre typing req('RNF-04')", () => {
    const w = mount(ChatBubble, {
      props: { role: "assistant", typing: true, activity: "Consultando tus facturas…" },
    });
    expect(w.text()).toBe("Consultando tus facturas…");
    expect(w.find(".sr-only").exists()).toBe(false);
    for (const icon of w.findAll("svg")) expect(icon.attributes("aria-hidden")).toBe("true");
  });

  it("actividad: con movimiento reducido la rueda se oculta y queda un icono fijo req('RNF-10')", () => {
    const w = mount(ChatBubble, { props: { role: "assistant", activity: "Buscando…" } });
    expect(w.get("[data-testid='activity-spinner']").classes()).toContain("motion-reduce:hidden");
    expect(w.get("[data-testid='activity-spinner']").classes()).toContain("animate-spin");
    expect(w.get("[data-testid='activity-idle']").classes()).toContain("motion-reduce:block");
    expect(w.get("[data-testid='activity-idle']").classes()).not.toContain("animate-spin");
  });

  it("CA-CH-38: un mensaje largo sin espacios se parte dentro de la burbuja req('RNF-10')", () => {
    const w = mount(ChatBubble, {
      props: { role: "assistant" },
      slots: { default: "x".repeat(400) },
    });
    const bubble = w.get("[data-role]").classes();
    expect(bubble).toEqual(expect.arrayContaining(["break-words", "max-w-[85%]"]));
  });

  it("la ranura footer va bajo el texto y no con la actividad ni los puntos req('RF-CO-03')", () => {
    const withText = mount(ChatBubble, {
      props: { role: "assistant" },
      slots: { default: "Texto", footer: "<p data-testid='pie'>Fuentes</p>" },
    });
    expect(withText.find("[data-testid='pie']").exists()).toBe(true);
    const busy = mount(ChatBubble, {
      props: { role: "assistant", activity: "x" },
      slots: { footer: "<p data-testid='pie'>Fuentes</p>" },
    });
    expect(busy.find("[data-testid='pie']").exists()).toBe(false);
  });
});
