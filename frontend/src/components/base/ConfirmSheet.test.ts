import { afterEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { online } from "@/lib/online";
import ConfirmSheet from "./ConfirmSheet.vue";

const props = { title: "Quitar", confirmLabel: "Sí", cancelLabel: "No" };

describe("ConfirmSheet", () => {
  it("es un diálogo modal con el foco inicial en la acción segura req('RNF-10')", async () => {
    const w = mount(ConfirmSheet, { props, attachTo: document.body });
    await nextTick();
    await nextTick();

    const dialog = w.get('[role="dialog"]');
    expect(dialog.attributes("aria-modal")).toBe("true");
    const titleId = dialog.attributes("aria-labelledby");
    expect(dialog.get("h2").attributes("id")).toBe(titleId);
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

  it("con la petición en curso no se puede cancelar: ya ha salido req('RF-PR-04')", async () => {
    const w = mount(ConfirmSheet, { props: { ...props, loading: true } });

    await w.trigger("keydown", { key: "Escape" });
    await w.findAll("button")[0]!.trigger("click");

    expect(w.emitted("cancel")).toBeUndefined();
  });

  it("sin acción intermedia ni texto no pinta de más req('RF-IN-07')", () => {
    const w = mount(ConfirmSheet, { props });

    expect(w.findAll("button")).toHaveLength(2);
    expect(w.find("p").exists()).toBe(false);
  });

  it("la ranura por defecto admite contenido propio req('RF-PR-04')", () => {
    const w = mount(ConfirmSheet, { props, slots: { default: "<ul><li>Cliente</li></ul>" } });

    expect(w.get("li").text()).toBe("Cliente");
  });

  it("atrapa el foco: Tab desde el último pasa al primero y Mayús+Tab al revés req('RNF-10')", async () => {
    const w = mount(ConfirmSheet, {
      props,
      slots: { default: '<input aria-label="campo" />' },
      attachTo: document.body,
    });
    await nextTick();
    await nextTick();
    const buttons = w.findAll("button");
    const input = w.get("input").element;
    const confirm = buttons[buttons.length - 1]!;
    const root = w.element as HTMLElement;
    const tab = (shiftKey: boolean) => {
      const event = new KeyboardEvent("keydown", {
        key: "Tab",
        shiftKey,
        bubbles: true,
        cancelable: true,
      });
      document.activeElement?.dispatchEvent(event);
      return event;
    };

    (confirm.element as HTMLElement).focus();
    expect(tab(false).defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(input);

    expect(tab(true).defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(confirm.element);
    expect(root.contains(document.activeElement)).toBe(true);
    w.unmount();
  });

  it("si hay que leerla antes, el foco empieza en el título y no sale de la hoja req('RNF-10') req('RNF-01')", async () => {
    const w = mount(ConfirmSheet, {
      props: { ...props, readFirst: true },
      attachTo: document.body,
    });
    await nextTick();
    await nextTick();
    expect(document.activeElement).toBe(w.get("h2").element);

    await w.get("h2").trigger("keydown", { key: "Tab", shiftKey: true });
    expect(document.activeElement?.textContent?.trim()).toBe("Sí");
    w.unmount();
  });

  it("al cerrarse devuelve el foco al elemento que la abrió req('RNF-10')", async () => {
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    opener.focus();
    const w = mount(ConfirmSheet, { props, attachTo: document.body });
    await nextTick();
    await nextTick();
    expect(document.activeElement).not.toBe(opener);

    w.unmount();

    expect(document.activeElement).toBe(opener);
    opener.remove();
  });

  it("Intro dentro de un campo no confirma req('RF-PR-04')", async () => {
    const w = mount(ConfirmSheet, { props, slots: { default: '<input aria-label="campo" />' } });
    const event = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });

    w.get("input").element.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(true);
    expect(w.emitted("confirm")).toBeUndefined();
  });

  it("con loading el botón de confirmar no emite dos veces req('RF-PR-04')", async () => {
    const w = mount(ConfirmSheet, { props: { ...props, loading: true } });
    const confirm = w.findAll("button").find((b) => b.text() === "Sí")!;

    await confirm.trigger("click");

    expect(confirm.attributes("aria-busy")).toBe("true");
    expect(w.emitted("confirm")).toBeUndefined();
  });
});

describe("ConfirmSheet que escribe en el servidor", () => {
  afterEach(() => (online.value = true));

  it("sin conexión no confirma, lo dice en la hoja y deja cancelar req('RF-MO-03')", async () => {
    const w = mount(ConfirmSheet, { props: { ...props, write: true, extraLabel: "Guardar" } });
    const button = (name: string) => w.findAll("button").find((b) => b.text() === name)!;
    online.value = false;
    await nextTick();
    expect(w.text()).toContain("Necesitas conexión para continuar.");
    expect(button("Sí").attributes("aria-describedby")).toBe("sheet-disabled-reason");
    await button("Sí").trigger("click");
    await button("Guardar").trigger("click");
    expect(w.emitted("confirm")).toBeUndefined();
    expect(w.emitted("extra")).toBeUndefined();
    await button("No").trigger("click");
    expect(w.emitted("cancel")).toHaveLength(1);

    online.value = true;
    await nextTick();
    await button("Sí").trigger("click");
    expect(w.emitted("confirm")).toHaveLength(1);
  });
});
