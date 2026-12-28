import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, type Router } from "vue-router";

const changePassword = vi.hoisted(() => vi.fn());
vi.mock("@/features/account/api", () => ({ changePassword }));

import { createAppRouter } from "@/app/router";
import { sessionEnded } from "@/features/account/accessState";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import SecurityView from "./SecurityView.vue";

let w: VueWrapper;
let router: Router;
const inputs = () => w.findAll<HTMLInputElement>("input[type='password']");
const problem = (type: string, status = 422) => ({
  ok: false,
  status,
  type: `/problemas/${type}`,
});

async function change(current: string, next: string) {
  await inputs()[0]!.setValue(current);
  await inputs()[1]!.setValue(next);
  await w.get("form").trigger("submit");
  await flushPromises();
}

beforeEach(() => {
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSessionStore();
  session.user = testUser();
  session.loaded = true;
  changePassword.mockReset();
  router = createAppRouter(createMemoryHistory());
  w = mount(SecurityView, {
    global: { plugins: [pinia, router] },
    attachTo: document.body,
  });
});
afterEach(() => w.unmount());

describe("Ajustes: cambiar la contraseña (docs/11 §5.1)", () => {
  it("la cambia, dice qué ha pasado con las sesiones y vacía los campos req('RF-AC-03')", async () => {
    changePassword.mockResolvedValue({ ok: true, data: null });
    await change("la-de-ahora", "una-nueva-bien-larga");
    expect(changePassword).toHaveBeenCalledWith("la-de-ahora", "una-nueva-bien-larga");
    expect(w.get("[role='status']").text()).toContain("Contraseña cambiada");
    expect(w.text()).toContain("Hemos cerrado tu sesión en los demás dispositivos.");
    expect(inputs().map((i) => i.element.value)).toEqual(["", ""]);
    // En este dispositivo se sigue dentro.
    expect(useSessionStore().user).not.toBeNull();
  });

  it("cada error sale en su campo y no se pierde lo escrito req('RF-AC-03')", async () => {
    await change("", "");
    expect(changePassword).not.toHaveBeenCalled();
    expect(inputs().map((i) => i.attributes("aria-invalid"))).toEqual(["true", "true"]);

    changePassword.mockResolvedValueOnce(problem("contrasena-actual-incorrecta"));
    await change("mala", "una-nueva-bien-larga");
    expect(w.text()).toContain("Esa no es tu contraseña actual.");
    expect(inputs().map((i) => i.attributes("aria-invalid"))).toEqual(["true", undefined]);

    changePassword.mockResolvedValueOnce(problem("contrasena-debil"));
    await change("la-de-ahora", "corta");
    expect(inputs().map((i) => i.attributes("aria-invalid"))).toEqual([undefined, "true"]);
    expect(inputs()[1]!.element.value).toBe("corta");
  });

  it("con demasiados intentos hay que esperar req('RF-AC-02')", async () => {
    changePassword.mockResolvedValue({ ...problem("demasiados-intentos", 429), retryAfter: 60 });
    await change("mala", "una-nueva-bien-larga");
    expect(w.get("[role='alert']").text()).toBe(
      "Demasiados intentos. Espera 1 minuto y vuelve a probar.",
    );
    await w.get("form").trigger("submit");
    expect(changePassword).toHaveBeenCalledTimes(1);
  });

  it("si la sesión ya no vale, va al acceso y lo dice req('RNF-08')", async () => {
    changePassword.mockResolvedValue(problem("no-autenticado", 401));
    await change("la-de-ahora", "una-nueva-bien-larga");
    expect(useSessionStore().user).toBeNull();
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("login"), {
      timeout: 5_000,
    });
    expect(sessionEnded.value).toBe(true);
  });

  it("los campos admiten el gestor de contraseñas y pegar req('RNF-10')", () => {
    expect(inputs().map((i) => i.attributes("autocomplete"))).toEqual([
      "current-password",
      "new-password",
    ]);
    expect(w.get("input[autocomplete='username']").element).toHaveProperty("value", "a@b.c");
    const paste = new Event("paste", { bubbles: true, cancelable: true });
    inputs()[1]!.element.dispatchEvent(paste);
    expect(paste.defaultPrevented).toBe(false);
  });
});
