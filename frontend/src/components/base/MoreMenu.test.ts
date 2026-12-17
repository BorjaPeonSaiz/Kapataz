import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import MoreMenu from "./MoreMenu.vue";

const items = [
  { key: "duplicate", label: "Duplicar" },
  { key: "discard", label: "Descartar la versión nueva" },
];

function mountMenu() {
  return mount(MoreMenu, {
    props: { label: "Más acciones", buttonLabel: "Más", items },
    attachTo: document.body,
  });
}

describe("MoreMenu", () => {
  it("el botón anuncia el menú y su estado req('RNF-10')", async () => {
    const w = mountMenu();
    const button = w.get("button");

    expect(button.attributes("aria-haspopup")).toBe("menu");
    expect(button.attributes("aria-expanded")).toBe("false");
    expect(button.classes()).toContain("min-h-11");

    await button.trigger("click");

    expect(button.attributes("aria-expanded")).toBe("true");
    expect(w.find("[role=menu]").exists()).toBe(true);
    expect(w.findAll("[role=menuitem]").map((i) => i.text())).toEqual([
      "Duplicar",
      "Descartar la versión nueva",
    ]);
    w.unmount();
  });

  it("al abrir el foco va a la primera opción y las flechas se mueven en círculo req('RNF-10')", async () => {
    const w = mountMenu();
    await w.get("button").trigger("click");
    await w.vm.$nextTick();
    const [first, second] = w.findAll("[role=menuitem]").map((i) => i.element as HTMLElement);

    expect(document.activeElement).toBe(first);
    await w.get("[role=menu]").trigger("keydown", { key: "ArrowDown" });
    expect(document.activeElement).toBe(second);
    await w.get("[role=menu]").trigger("keydown", { key: "ArrowDown" });
    expect(document.activeElement).toBe(first);
    await w.get("[role=menu]").trigger("keydown", { key: "ArrowUp" });
    expect(document.activeElement).toBe(second);
    await w.get("[role=menu]").trigger("keydown", { key: "Home" });
    expect(document.activeElement).toBe(first);
    w.unmount();
  });

  it("Escape cierra y devuelve el foco al botón req('RNF-10')", async () => {
    const w = mountMenu();
    await w.get("button").trigger("click");
    await w.vm.$nextTick();

    await w.get("[role=menu]").trigger("keydown", { key: "Escape" });

    expect(w.find("[role=menu]").exists()).toBe(false);
    expect(document.activeElement).toBe(w.get("button").element);
    w.unmount();
  });

  it("elegir una opción la emite, cierra y deja el foco en el botón req('RNF-10')", async () => {
    const w = mountMenu();
    await w.get("button").trigger("click");

    await w.findAll("[role=menuitem]")[1]!.trigger("click");

    expect(w.emitted("select")?.[0]).toEqual(["discard"]);
    expect(w.find("[role=menu]").exists()).toBe(false);
    expect(document.activeElement).toBe(w.get("button").element);
    w.unmount();
  });

  it("como navegación, el botón dice con aria-current que la página está dentro req('RNF-10')", () => {
    const inside = mount(MoreMenu, {
      props: { label: "Más secciones", buttonLabel: "Más", items, current: true },
    });
    expect(inside.get("button").attributes("aria-current")).toBe("page");
    const outside = mount(MoreMenu, {
      props: { label: "Más secciones", buttonLabel: "Más", items },
    });
    expect(outside.get("button").attributes("aria-current")).toBeUndefined();
  });
});
