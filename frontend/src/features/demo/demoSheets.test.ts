import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createI18n } from "vue-i18n";
import type { Component } from "vue";

const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { navigation } from "@/api/space";
import esES from "@/i18n/es-ES";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import DemoBand from "./DemoBand.vue";
import DemoEnterSheet from "./DemoEnterSheet.vue";
import DemoTryButton from "./DemoTryButton.vue";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": status < 400 ? "application/json" : "application/problem+json" },
  });
const requests = () => fetchMock.mock.calls.map(([r]) => r as Request);

let reload: ReturnType<typeof vi.spyOn>;

function mountWith(component: Component, user = testUser()) {
  useSessionStore().user = user;
  const i18n = createI18n({ legacy: false, locale: "es-ES", messages: { "es-ES": esES } });
  return mount(component, { global: { plugins: [i18n] }, attachTo: document.body });
}

beforeEach(() => {
  setActivePinia(createPinia());
  fetchMock.mockReset();
  reload = vi.spyOn(navigation, "reload").mockImplementation(() => undefined);
  document.cookie = "kapataz_csrf=token";
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("Hoja de la demostración", () => {
  it("sin datos cargados pide el oficio, avisa de la espera y entra req('RF-CF-04')", async () => {
    let finish: (r: Response) => void = () => undefined;
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => (finish = resolve)));
    let enter: (r: Response) => void = () => undefined;
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => (enter = resolve)));
    const w = mountWith(DemoEnterSheet);
    const confirm = w.get("[data-testid='sheet-confirm']");
    expect(w.get("h2").text()).toBe("Probar con datos de ejemplo");
    expect(w.findAll("label").map((l) => l.text())).toEqual(["Electricista", "Albañil"]);

    // Sin oficio no se carga nada.
    expect(confirm.attributes("aria-disabled")).toBe("true");
    await confirm.trigger("click");
    expect(fetchMock).not.toHaveBeenCalled();

    await w.get("input[value='albanil']").setValue();
    await confirm.trigger("click");
    await flushPromises();
    expect(w.get("[role='status']").text()).toBe(
      "Preparando los datos de ejemplo. Tarda unos segundos.",
    );
    // La petición ya ha salido: la hoja no se cierra.
    await w.get("[role='dialog']").trigger("keydown", { key: "Escape" });
    expect(w.emitted("close")).toBeUndefined();

    finish(json(200, { space: "own", demo_available: true }));
    await flushPromises();
    // Ya hay datos, pero hasta que entra la hoja no cambia de texto.
    expect(w.get("h2").text()).toBe("Probar con datos de ejemplo");
    expect(w.get("[role='status']").text()).toContain("Preparando los datos de ejemplo");
    enter(json(200, { space: "demo" }));
    await flushPromises();
    expect(requests().map((r) => r.method)).toEqual(["POST", "PUT"]);
    expect(reload).toHaveBeenCalledWith("/");
  });

  it("con los datos cargados solo entra, sin preguntar el oficio req('RF-CF-04')", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { space: "demo" }));
    const w = mountWith(DemoEnterSheet, testUser({ demo_available: true }));
    expect(w.get("h2").text()).toBe("Entrar en la demostración");
    expect(w.find("fieldset").exists()).toBe(false);
    await w.get("[data-testid='sheet-confirm']").trigger("click");
    await flushPromises();
    expect(requests().map((r) => r.method)).toEqual(["PUT"]);
  });

  it("si la carga falla lo dice y deja repetirla req('RF-CF-04')", async () => {
    fetchMock.mockResolvedValueOnce(json(503, { type: "/problemas/demostracion-no-cargada" }));
    const w = mountWith(DemoEnterSheet);
    await w.get("input[value='electricista']").setValue();
    const confirm = w.get("[data-testid='sheet-confirm']");
    await confirm.trigger("click");
    await flushPromises();
    expect(w.get("[role='alert']").text()).toContain("No ha quedado nada a medias");
    expect(confirm.attributes("aria-disabled")).toBeUndefined();
    expect(reload).not.toHaveBeenCalled();
  });
});

describe("«Probar con datos de ejemplo» en los estados vacíos", () => {
  it("abre la hoja en la cuenta propia req('RF-CF-04')", async () => {
    const w = mountWith(DemoTryButton);
    await w.get("button").trigger("click");
    expect(w.get("[role='dialog']").text()).toContain("Elige un oficio");
  });

  it("no sale dentro de la demostración req('RF-CF-04')", () => {
    const w = mountWith(DemoTryButton, testUser({ space: "demo", demo_available: true }));
    expect(w.find("button").exists()).toBe(false);
  });

  it("sin suscripción solo sale si los datos ya están cargados req('RN-12')", () => {
    useQuotesStore().readOnly = true;
    expect(mountWith(DemoTryButton).find("button").exists()).toBe(false);
    const loaded = mountWith(DemoTryButton, testUser({ demo_available: true }));
    expect(loaded.find("button").exists()).toBe(true);
  });
});

describe("Vaciar desde la banda", () => {
  const inDemo = () => mountWith(DemoBand, testUser({ space: "demo", demo_available: true }));
  // El botón lleva también el texto corto del móvil, oculto al lector de pantalla.
  const button = (w: ReturnType<typeof inDemo>, text: string) =>
    w.findAll("button").find((b) => b.text().endsWith(text))!;

  it("no borra nada hasta confirmarlo req('RF-CF-04')", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { space: "own" }));
    const w = inDemo();
    await button(w, "Vaciar datos de ejemplo").trigger("click");
    expect(w.get("[role='dialog']").text()).toContain(
      "Se borran los datos de ejemplo. Los tuyos no se tocan.",
    );
    expect(fetchMock).not.toHaveBeenCalled();
    await button(w, "Volver").trigger("click");
    expect(w.find("[role='dialog']").exists()).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();

    await button(w, "Vaciar datos de ejemplo").trigger("click");
    await w.get("[data-testid='sheet-confirm']").trigger("click");
    await flushPromises();
    expect(requests().map((r) => r.method)).toEqual(["DELETE"]);
    expect(reload).toHaveBeenCalledWith("/");
  });

  it("si falla, el motivo se lee en la hoja req('RF-CF-04')", async () => {
    fetchMock.mockResolvedValueOnce(json(409, { type: "/problemas/demostracion-en-uso" }));
    const w = inDemo();
    await button(w, "Vaciar datos de ejemplo").trigger("click");
    await w.get("[data-testid='sheet-confirm']").trigger("click");
    await flushPromises();
    expect(w.findAll("[role='alert']")).toHaveLength(1);
    expect(w.get("[role='dialog'] [role='alert']").text()).toContain(
      "Se está trabajando con los datos de ejemplo",
    );
  });
});
