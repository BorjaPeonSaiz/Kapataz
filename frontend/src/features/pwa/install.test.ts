import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";

const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) Safari/604.1";
const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15";

async function load() {
  vi.resetModules();
  const install = await import("./install");
  const { default: InstallSection } = await import("./InstallSection.vue");
  install.listenForInstall();
  return { ...install, section: () => mount(InstallSection) };
}
function offer() {
  const event = Object.assign(new Event("beforeinstallprompt", { cancelable: true }), {
    prompt: vi.fn(async () => undefined),
    userChoice: Promise.resolve({ outcome: "accepted" }),
  });
  window.dispatchEvent(event);
  return event;
}
const device = (userAgent: string, maxTouchPoints = 0) => {
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(userAgent);
  Object.defineProperty(navigator, "maxTouchPoints", { configurable: true, value: maxTouchPoints });
};

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, "maxTouchPoints");
});

describe("Instalar Kapataz (docs/11 §11)", () => {
  it("con un navegador que lo ofrece, un botón que abre su diálogo una vez req('RF-MO-01')", async () => {
    const { section } = await load();
    const w = section();
    expect(w.find("section").exists()).toBe(false);
    const event = offer();
    // Sin esto, Android pone además su propia barra.
    expect(event.defaultPrevented).toBe(true);
    await w.vm.$nextTick();
    await w.get("button").trigger("click");
    expect(event.prompt).toHaveBeenCalledTimes(1);
    expect(w.find("section").exists()).toBe(false);
  });

  it.each([
    ["un iPhone", IPHONE, 5],
    ["un iPad, que dice ser un Mac", MAC, 5],
  ])("en %s explica el camino, sin botón req('RF-MO-01')", async (_, userAgent, touch) => {
    device(userAgent, touch);
    const w = (await load()).section();
    expect(w.text()).toContain("Pulsa Compartir y luego «Añadir a pantalla de inicio».");
    expect(w.find("button").exists()).toBe(false);
  });

  it("en un Mac de verdad no dice nada que no se pueda hacer req('RF-MO-01')", async () => {
    device(MAC);
    expect((await load()).section().find("section").exists()).toBe(false);
  });

  it("ya instalada, no se ofrece req('RF-MO-01')", async () => {
    device(IPHONE, 5);
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("standalone") }));
    expect((await load()).installWay.value).toBeNull();

    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    const { installWay } = await load();
    offer();
    expect(installWay.value).toBe("button");
    window.dispatchEvent(new Event("appinstalled"));
    expect(installWay.value).toBeNull();
  });

  it("se sugiere una sola vez por dispositivo, y solo si se puede con un botón req('RF-MO-01')", async () => {
    let app = await load();
    app.suggestInstall();
    expect(app.suggesting.value).toBe(false);
    offer();
    // No se había gastado: entonces no se podía instalar.
    app.suggestInstall();
    expect(app.suggesting.value).toBe(true);

    app = await load();
    offer();
    app.suggestInstall();
    expect(app.suggesting.value).toBe(false);
  });
});
