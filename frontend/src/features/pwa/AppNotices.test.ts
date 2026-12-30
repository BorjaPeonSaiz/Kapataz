import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, onBeforeRouteLeave } from "vue-router";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});
const leave = vi.hoisted(() => ({ allowed: true }));
// La pantalla abierta: su guarda decide si se puede salir, como la de un editor.
vi.mock("@/features/profile/ProfileView.vue", () => ({
  default: {
    setup: () => {
      onBeforeRouteLeave(() => leave.allowed);
    },
    template: "<main>Mis datos</main>",
  },
}));

// Una pantalla de la versión anterior: su fichero ya no está.
const chunk = vi.hoisted(() => ({ gone: false }));
vi.mock("@/features/purchases/PurchaseListView.vue", () => {
  if (chunk.gone) throw new TypeError("Failed to fetch dynamically imported module");
  return { default: { template: "<main>Compras</main>" } };
});

import App from "@/app/App.vue";
import { createAppRouter } from "@/app/router";
import { navigation } from "@/api/space";
import { online } from "@/lib/online";
import { trackUnsaved } from "@/lib/unsavedWork";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import { suggesting } from "./install";
import { page, updateReady } from "./updates";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

let w: VueWrapper;
async function open(path = "/mis-datos", user = true) {
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSessionStore();
  if (user) {
    session.user = testUser();
    session.loaded = true;
  }
  const router = createAppRouter(createMemoryHistory());
  await router.push(path);
  w = mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body });
  await flushPromises();
  return { router, session };
}
const notices = () => w.get("[data-testid='app-notices']").text();
const button = (name: string) => w.findAll("button").find((b) => b.text() === name)!;

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(async () => json({ status: "ok", version: "1.2.0" }));
  leave.allowed = true;
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  w.unmount();
  online.value = true;
  updateReady.value = false;
  suggesting.value = false;
});

describe("Sin conexión", () => {
  it("lo avisa, y al volver lo dice tres segundos req('RF-MO-03')", async () => {
    await open();
    expect(notices()).toBe("");
    vi.useFakeTimers();
    window.dispatchEvent(new Event("offline"));
    await flushPromises();
    expect(notices()).toContain("Sin conexión");
    expect(notices()).toContain("no guardar ni emitir nada hasta que vuelva");
    expect(w.text()).toContain("Mis datos");

    window.dispatchEvent(new Event("online"));
    await flushPromises();
    expect(notices()).toBe("Ya tienes conexión");
    await vi.advanceTimersByTimeAsync(3_000);
    expect(notices()).toBe("");
  });

  it("abierta sin red, lo dice sin echar al acceso, y sigue sola al volver req('RF-MO-03')", async () => {
    online.value = false;
    fetchMock.mockRejectedValue(new TypeError("offline"));
    const { router } = await open("/mis-datos", false);
    expect(router.currentRoute.value.name).toBe("profile");
    const start = w.get("[data-testid='offline-start']");
    expect(start.text()).toContain("Sin conexión");
    expect(start.text()).toContain("Tus datos están en el servidor");
    // Un solo aviso, y ninguna pantalla de la cuenta.
    expect(notices()).toBe("");
    expect(w.find("[data-testid='app-header']").exists()).toBe(false);
    expect(w.text()).not.toContain("Mis datos");

    fetchMock.mockImplementation(async () => json(testUser()));
    window.dispatchEvent(new Event("online"));
    await flushPromises();
    expect(w.find("[data-testid='offline-start']").exists()).toBe(false);
    expect(w.text()).toContain("Mis datos");
  });

  it("con red y el servidor caído, no dice «sin conexión» ni «entra» req('RF-MO-03')", async () => {
    fetchMock.mockImplementation(async () => new Response(null, { status: 502 }));
    const { router } = await open("/mis-datos", false);
    expect(w.text()).toContain("No hemos podido conectar");

    // Contesta, pero la sesión ya no vale: ahora sí, al acceso.
    fetchMock.mockImplementation(async () => json({}, 401));
    await button("Volver a intentarlo").trigger("click");
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("login"));
  });

  it("si al volver la red ya no hay sesión, no asoma ninguna pantalla de la cuenta req('RF-MO-03') req('RF-AC-02')", async () => {
    online.value = false;
    fetchMock.mockRejectedValue(new TypeError("offline"));
    const { router } = await open("/mis-datos", false);
    const seen: string[] = [];
    const observer = new MutationObserver(() => seen.push(document.body.textContent ?? ""));
    observer.observe(document.body, { childList: true, subtree: true });
    fetchMock.mockImplementation(async () => json({}, 401));
    window.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("login"));
    await flushPromises();
    observer.disconnect();
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.filter((text) => text.includes("Mis datos"))).toEqual([]);
  });

  it("una petición colgada no deja la app en blanco para siempre req('RF-MO-03')", async () => {
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(AbortSignal.abort());
    fetchMock.mockImplementation((r: Request) =>
      r.signal.aborted ? Promise.reject(r.signal.reason) : new Promise(() => undefined),
    );
    await open("/mis-datos", false);
    expect(timeout).toHaveBeenCalled();
    expect(w.text()).toContain("No hemos podido conectar");
  });
});

it("la región que anuncia los avisos existe antes que ellos, y es una sola req('RF-MO-03') req('RNF-10')", async () => {
  await open();
  const live = w.get("[data-testid='app-notices']");
  expect(live.attributes("role")).toBe("status");
  online.value = false;
  await flushPromises();
  expect(live.text()).toContain("Sin conexión");
  expect(live.find("[role='status'], [role='alert']").exists()).toBe(false);
});

it("S10-48: al cerrar sesión en otra ventana, esta quita la pantalla y va al acceso req('RF-AC-02')", async () => {
  const reload = vi.spyOn(navigation, "reload").mockImplementation(() => undefined);
  const { session } = await open();
  expect(w.text()).toContain("Mis datos");
  const tell = (key: string, newValue: string | null) =>
    window.dispatchEvent(new StorageEvent("storage", { key, newValue }));
  // Ni otra marca ni su borrado.
  tell("kapataz.theme", "dark");
  tell("kapataz.loggedOut", null);
  await flushPromises();
  expect(w.text()).toContain("Mis datos");

  tell("kapataz.loggedOut", "1");
  await flushPromises();
  expect(w.text()).not.toContain("Mis datos");
  expect(w.find("[data-testid='app-header']").exists()).toBe(false);
  expect(session.user).toBeNull();
  expect(reload).toHaveBeenCalledExactlyOnceWith("/acceso");
});

describe("Versión nueva", () => {
  it("avisa con el número y no recarga sola req('RF-MO-04')", async () => {
    const replace = vi.spyOn(page, "replace").mockImplementation(() => undefined);
    await open();
    updateReady.value = true;
    await flushPromises();
    expect(notices()).toContain("Hay una versión nueva");
    expect(notices()).toContain("Versión 1.2.0");
    expect(replace).not.toHaveBeenCalled();
    await button("Actualizar").trigger("click");
    await flushPromises();
    expect(replace).toHaveBeenCalledWith("/mis-datos");
  });

  it("si la pantalla no deja salir, no se actualiza ni se mueve req('RF-MO-04')", async () => {
    const replace = vi.spyOn(page, "replace").mockImplementation(() => undefined);
    const { router } = await open();
    leave.allowed = false;
    updateReady.value = true;
    await flushPromises();
    await button("Actualizar").trigger("click");
    await flushPromises();
    expect(replace).not.toHaveBeenCalled();
    expect(router.currentRoute.value.name).toBe("profile");
    expect(button("Actualizar").attributes("aria-disabled")).toBeUndefined();
  });

  it("con algo a medio escribir sin guarda, pregunta antes req('RF-MO-04')", async () => {
    const replace = vi.spyOn(page, "replace").mockImplementation(() => undefined);
    const forget = trackUnsaved(() => true);
    await open();
    updateReady.value = true;
    await flushPromises();
    await button("Actualizar").trigger("click");
    const dialog = () => w.find("[role='dialog']");
    expect(dialog().text()).toContain("Lo que no hayas enviado o guardado en esta pantalla");
    await button("Ahora no").trigger("click");
    expect(dialog().exists()).toBe(false);
    expect(replace).not.toHaveBeenCalled();

    await button("Actualizar").trigger("click");
    await w.get("[data-testid='sheet-confirm']").trigger("click");
    await flushPromises();
    expect(replace).toHaveBeenCalledWith("/mis-datos");
    forget();
  });

  it("activada en otra pestaña, una pantalla que ya no existe se abre actualizando req('RF-MO-04')", async () => {
    const replace = vi.spyOn(page, "replace").mockImplementation(() => undefined);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const { router } = await open();
    updateReady.value = true;
    chunk.gone = true;
    await router.push("/compras").catch(() => undefined);
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/compras"));
  });

  it("la pantalla de paso, abierta a mano, lleva al chat req('RF-MO-04')", async () => {
    const { router } = await open("/actualizando");
    expect(router.currentRoute.value.name).toBe("chat");
  });
});

it("la sugerencia de instalarla se puede cerrar req('RF-MO-01')", async () => {
  await open();
  suggesting.value = true;
  await flushPromises();
  expect(notices()).toContain("Ten Kapataz a mano");
  await w.get("button[aria-label='Cerrar la sugerencia']").trigger("click");
  expect(notices()).toBe("");
});
