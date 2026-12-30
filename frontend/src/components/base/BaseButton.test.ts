import { afterEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { online } from "@/lib/online";
import BaseButton from "./BaseButton.vue";

describe("BaseButton", () => {
  it("botón con foco visible req('RNF-10')", () => {
    const w = mount(BaseButton, { slots: { default: "Entrar" } });
    expect(w.classes()).toContain("focus-ring");
  });

  it("objetivo táctil de 44 px (48 px el grande) req('RNF-09')", () => {
    expect(mount(BaseButton).classes()).toContain("min-h-11");
    expect(mount(BaseButton, { props: { size: "lg" } }).classes()).toContain("min-h-12");
  });

  it("botón en píldora y variante primaria por defecto req('RNF-10')", () => {
    const w = mount(BaseButton);
    expect(w.classes()).toContain("rounded-full");
    expect(w.classes()).toContain("bg-primary");
  });

  it.each([
    ["secondary", "border-border-strong"],
    ["ghost", "text-primary"],
    ["danger", "bg-danger"],
  ] as const)("variante %s req('RNF-10')", (variant, cls) => {
    expect(mount(BaseButton, { props: { variant } }).classes()).toContain(cls);
  });

  it("deshabilitado usa aria-disabled y no emite clic req('RNF-10')", async () => {
    const w = mount(BaseButton, { props: { disabled: true } });
    expect(w.attributes("aria-disabled")).toBe("true");
    await w.trigger("click");
    expect(w.emitted("click")).toBeUndefined();
  });

  it("cargando muestra spinner, aria-busy y no es clicable req('RNF-10')", async () => {
    const w = mount(BaseButton, { props: { loading: true } });
    expect(w.attributes("aria-busy")).toBe("true");
    expect(w.attributes("aria-disabled")).toBe("true");
    expect(w.find("svg[aria-hidden='true']").exists()).toBe(true);
    await w.trigger("click");
    expect(w.emitted("click")).toBeUndefined();
  });

  it("activo emite el clic infra('comportamiento del componente base, no accesibilidad')", async () => {
    const w = mount(BaseButton);
    await w.trigger("click");
    expect(w.emitted("click")).toHaveLength(1);
  });

  it("la variante fiscal lleva tinta, borde doble y candado; cargando, sin candado req('RF-FA-02') req('RNF-10')", () => {
    const w = mount(BaseButton, { props: { variant: "fiscal" }, slots: { default: "Emitir" } });
    expect(w.classes()).toEqual(expect.arrayContaining(["bg-issued", "border-double"]));
    expect(w.get("[data-testid=fiscal-lock]").attributes("aria-hidden")).toBe("true");
    const busy = mount(BaseButton, { props: { variant: "fiscal", loading: true } });
    expect(busy.find("[data-testid=fiscal-lock]").exists()).toBe(false);
  });
});

describe("BaseButton que escribe en el servidor", () => {
  afterEach(() => (online.value = true));

  it("sin conexión se apaga, dice por qué y vuelve solo req('RF-MO-03')", async () => {
    const w = mount(BaseButton, { props: { write: true } });
    expect(w.attributes("aria-disabled")).toBeUndefined();
    online.value = false;
    await w.vm.$nextTick();
    expect(w.attributes("aria-disabled")).toBe("true");
    expect(w.attributes("aria-describedby")).toBe("offline-notice");
    await w.trigger("click");
    expect(w.emitted("click")).toBeUndefined();
    online.value = true;
    await w.vm.$nextTick();
    await w.trigger("click");
    expect(w.emitted("click")).toHaveLength(1);
  });

  it("el motivo de sin conexión se suma al que ya tuviera req('RF-MO-03') req('RNF-10')", async () => {
    const w = mount(BaseButton, { props: { write: true, ariaDescribedby: "ayuda" } });
    expect(w.attributes("aria-describedby")).toBe("ayuda");
    online.value = false;
    await w.vm.$nextTick();
    expect(w.attributes("aria-describedby")).toBe("ayuda offline-notice");
    await w.setProps({ ariaDescribedby: undefined });
    expect(w.attributes("aria-describedby")).toBe("offline-notice");
  });

  it("uno que no escribe sigue igual sin conexión req('RF-MO-03')", async () => {
    online.value = false;
    const w = mount(BaseButton);
    await w.trigger("click");
    expect(w.emitted("click")).toHaveLength(1);
  });
});
