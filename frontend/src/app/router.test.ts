import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, onBeforeRouteLeave } from "vue-router";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});
// App pide la dirección de soporte al abrirse; aquí se cuentan las demás peticiones.
vi.mock("@/api/support", () => ({ keepSupportLoaded: () => {} }));
type Decision = boolean | (() => Promise<boolean>);
const leave = vi.hoisted(() => ({ decide: true as Decision }));
// La pantalla que se deja: decide si se puede salir, como un editor con cambios sin guardar.
vi.mock("@/features/profile/ProfileView.vue", () => ({
  default: {
    setup: () => {
      onBeforeRouteLeave(() =>
        typeof leave.decide === "function" ? leave.decide() : leave.decide,
      );
    },
    template: "<main>Mis datos</main>",
  },
}));

import App from "./App.vue";
import { createAppRouter } from "./router";
import { navigation } from "@/api/space";
import { leaveQuestion } from "@/components/editor/leaveQuestion";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";

async function openProfile() {
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSessionStore();
  session.user = testUser();
  session.loaded = true;
  const router = createAppRouter(createMemoryHistory());
  await router.push("/mis-datos");
  const w = mount(App, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { w, router, session };
}

async function clickLogout(w: Awaited<ReturnType<typeof openProfile>>["w"]) {
  await w.get("nav button[aria-haspopup='menu']").trigger("click");
  await w
    .findAll("[role='menuitem']")
    .find((i) => i.text() === "Cerrar sesión")!
    .trigger("click");
  await flushPromises();
}

beforeEach(() => {
  leave.decide = true;
  localStorage.clear();
  fetchMock.mockReset();
  document.cookie = "kapataz_csrf=token";
});

afterEach(() => vi.restoreAllMocks());

describe("Cerrar sesión desde el menú (docs/11 §3)", () => {
  it("cierra la sesión y lleva al acceso req('RF-AC-02')", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    const { w, router, session } = await openProfile();
    await clickLogout(w);
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("login"));
    const urls = fetchMock.mock.calls.map((c) => new URL((c[0] as Request).url).pathname);
    expect(urls).toEqual(["/api/auth/logout"]);
    expect(session.user).toBeNull();
    expect(session.leaving).toBe(false);
  });

  it("si la pantalla no deja salir, la sesión sigue abierta req('RF-AC-02')", async () => {
    leave.decide = false;
    const { w, router, session } = await openProfile();
    await clickLogout(w);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(session.user).not.toBeNull();
    expect(session.leaving).toBe(false);
    expect(router.currentRoute.value.name).toBe("profile");
  });

  it("mientras se cierra, lo dice; sin red, sale igual req('RNF-08') req('RNF-10')", async () => {
    let fail: (e: Error) => void = () => {};
    fetchMock.mockReturnValue(new Promise((_, reject) => (fail = reject)));
    const { w, router, session } = await openProfile();
    await clickLogout(w);
    expect(w.get("header [role='status']").text()).toBe("Cerrando sesión…");
    fail(new TypeError("offline"));
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("login"));
    expect(session.user).toBeNull();
    expect(session.closing).toBe(false);
    // El servidor no lo ha confirmado: el acceso no lo da por cerrado.
    await vi.waitFor(() => expect(w.find("[data-testid='logout-pending']").exists()).toBe(true));
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    await w.get("[data-testid='logout-pending'] button").trigger("click");
    await flushPromises();
    expect(w.find("[data-testid='logout-pending']").exists()).toBe(false);
  });

  it("S10-23: «atrás» mientras se cierra no deja datos a la vista req('RF-AC-02')", async () => {
    const reload = vi.spyOn(navigation, "reload").mockImplementation(() => undefined);
    let respond: (r: Response) => void = () => {};
    fetchMock.mockReturnValue(new Promise((r) => (respond = r)));
    const { w, router, session } = await openProfile();
    await clickLogout(w);
    void router.push("/facturas");
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("profile");
    respond(new Response(null, { status: 204 }));
    await vi.waitFor(() => expect(session.leaving).toBe(false));
    expect(session.user).toBeNull();
    expect(reload).toHaveBeenCalledWith("/acceso");
  });

  it("S10-24: con la pregunta de salir abierta, otra navegación no bloquea «Cerrar sesión» req('RF-AC-02')", async () => {
    const question = leaveQuestion(() => undefined);
    leave.decide = question.ask;
    const { w, router, session } = await openProfile();
    await clickLogout(w);
    expect(session.leaving).toBe(true);
    void router.push("/facturas");
    await flushPromises();
    expect(session.leaving).toBe(false);
    question.answer(false);
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("profile");

    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    await clickLogout(w);
    question.answer(true);
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("login"));
    expect(session.user).toBeNull();
  });

  it("con sesión, el acceso lleva al chat req('RF-AC-02')", async () => {
    fetchMock.mockResolvedValue(new Response("{}", { status: 500 }));
    const { router } = await openProfile();
    await router.push("/acceso");
    expect(router.currentRoute.value.name).toBe("chat");
  });
});
