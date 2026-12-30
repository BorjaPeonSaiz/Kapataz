import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, type Router } from "vue-router";

const changePassword = vi.hoisted(() => vi.fn());
vi.mock("@/features/account/api", () => ({ changePassword }));
const security = vi.hoisted(() => ({
  getSecondFactor: vi.fn(),
  prepareSecondFactor: vi.fn(),
  activateSecondFactor: vi.fn(),
  renewRecoveryCodes: vi.fn(),
  disableSecondFactor: vi.fn(),
  getOpenSessions: vi.fn(),
  closeSession: vi.fn(),
  closeOtherSessions: vi.fn(),
}));
vi.mock("./securityApi", () => security);

import { createAppRouter } from "@/app/router";
import { sessionEnded } from "@/features/account/accessState";
import { hasUnsavedWork } from "@/lib/unsavedWork";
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

const button = (text: string) => w.findAll("button").find((b) => b.text() === text)!;
const field = (label: string) => {
  const found = w.findAll("label").find((l) => l.text() === label);
  return w.get<HTMLInputElement>(`#${found!.attributes("for")}`);
};
async function press(text: string) {
  await button(text).trigger("click");
  await flushPromises();
}
const factor = (active: boolean, left = 0) => ({
  ok: true,
  data: { active, recovery_codes_left: left },
});
const openSession = (
  id: string,
  browser: string | null,
  system: string | null,
  current = false,
) => ({
  id,
  browser,
  system,
  current,
  last_seen_at: new Date(Date.now() - 5 * 60_000).toISOString(),
});
const SESSIONS = [
  openSession("s1", "Chrome", "Android", true),
  openSession("s2", "Firefox", "Windows"),
  openSession("s3", null, null),
];

it("lo escrito cuenta como sin guardar hasta que se cambia la contraseña req('RF-MO-04')", async () => {
  show();
  await router.isReady().catch(() => undefined);
  changePassword.mockResolvedValue(problem("contrasena-debil"));
  await change("la-actual", "corta");
  expect(hasUnsavedWork()).toBe(true);
  changePassword.mockResolvedValue({ ok: true, data: undefined });
  await change("la-actual", "una-contrasena-larga");
  expect(hasUnsavedWork()).toBe(false);
});

function show() {
  w?.unmount();
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSessionStore();
  session.user = testUser();
  session.loaded = true;
  router = createAppRouter(createMemoryHistory());
  w = mount(SecurityView, {
    global: { plugins: [pinia, router] },
    attachTo: document.body,
  });
  return flushPromises();
}

beforeEach(async () => {
  changePassword.mockReset();
  Object.values(security).forEach((mock) => mock.mockReset());
  security.getSecondFactor.mockResolvedValue(factor(false));
  security.getOpenSessions.mockResolvedValue({ ok: true, data: { items: SESSIONS } });
  await show();
});
afterEach(() => {
  w.unmount();
  vi.unstubAllGlobals();
});

describe("Ajustes: cambiar la contraseña (docs/11 §5.1)", () => {
  it("la cambia, dice qué ha pasado con las sesiones y vacía los campos req('RF-AC-03')", async () => {
    changePassword.mockResolvedValue({ ok: true, data: null });
    await change("la-de-ahora", "una-nueva-bien-larga");
    expect(changePassword).toHaveBeenCalledWith("la-de-ahora", "una-nueva-bien-larga");
    expect(w.get("[role='status']").text()).toContain("Contraseña cambiada");
    expect(w.text()).toContain("Hemos cerrado tu sesión en los demás dispositivos.");
    expect(inputs().map((i) => i.element.value)).toEqual(["", ""]);
    // Las demás se han cerrado: la lista se vuelve a pedir.
    expect(security.getOpenSessions).toHaveBeenCalledTimes(2);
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

  it("con demasiados intentos hay que esperar req('RF-AC-01')", async () => {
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

describe("Ajustes: verificación en dos pasos (docs/11 §5.4)", () => {
  const CODES = Array.from({ length: 10 }, (_, i) => `ABCD${i}-FGHJK`);
  const SETUP = {
    ok: true,
    data: {
      secret: "JBSWY3DPEHPK3PXP",
      app_uri: "otpauth://totp/Kapataz",
      qr: ["101", "010", "111"],
    },
  };
  // Con uno de recuperación también vale, y el campo se llama «Código» a secas.
  const codeField = () =>
    w.findAll("label").some((l) => l.text() === "Código")
      ? field("Código")
      : field("Código de 6 cifras");
  async function sendCode(password = "mi-contrasena", code = "123456") {
    await field("Contraseña").setValue(password);
    await codeField().setValue(code);
    await w.findAll("form").at(-1)!.trigger("submit");
    await flushPromises();
  }

  it("se activa con la contraseña y un código, y no se sigue sin guardar los de recuperación req('RF-AC-04')", async () => {
    security.prepareSecondFactor.mockResolvedValue(SETUP);
    security.activateSecondFactor.mockResolvedValue({ ok: true, data: { recovery_codes: CODES } });
    await press("Activar");
    expect(w.get("[data-testid='second-factor-key']").text()).toBe("JBSW Y3DP EHPK 3PXP");
    // Cuatro cuadros de margen, y los seguidos en un solo trazo.
    const qr = w.get("svg[role='img']");
    expect(qr.attributes("viewBox")).toBe("0 0 11 11");
    expect(qr.get("path").attributes("d")).toBe("M4 4h1v1h-1zM6 4h1v1h-1zM5 5h1v1h-1zM4 6h3v1h-3z");

    await sendCode();
    expect(security.activateSecondFactor).toHaveBeenCalledWith("mi-contrasena", "123456");
    expect(w.text()).toContain("Guarda tus códigos de recuperación");
    for (const code of CODES) expect(w.text()).toContain(code);
    expect(button("Terminar").attributes("aria-disabled")).toBe("true");
    await press("Terminar");
    expect(w.text()).toContain(CODES[0]);

    security.getSecondFactor.mockResolvedValue(factor(true, 10));
    await w.get("input[type='checkbox']").setValue(true);
    await press("Terminar");
    expect(w.text()).not.toContain(CODES[0]);
    expect(w.text()).toContain("Verificación en dos pasos activada");
    expect(w.text()).toContain("Te quedan 10 códigos de recuperación.");
  });

  it("en el móvil van primero el enlace y la clave, y el QR se pide req('RF-AC-04') req('RNF-09')", async () => {
    vi.stubGlobal("matchMedia", () => ({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    security.prepareSecondFactor.mockResolvedValue(SETUP);
    await press("Activar");
    const link = w.findAll("a").find((a) => a.text() === "Abrir en mi app de códigos");
    expect(link!.attributes("href")).toBe("otpauth://totp/Kapataz");
    expect(w.find("svg[role='img']").exists()).toBe(false);
    await press("Ver el código QR");
    expect(w.find("svg[role='img']").exists()).toBe(true);
  });

  it("los códigos se copian y se descargan; si no se puede copiar, lo dice req('RF-AC-04')", async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error());
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    security.getSecondFactor.mockResolvedValue(factor(true, 2));
    await show();
    security.renewRecoveryCodes.mockResolvedValue({ ok: true, data: { recovery_codes: CODES } });
    await press("Pedir códigos nuevos");
    await sendCode();
    await press("Copiar");
    expect(writeText).toHaveBeenCalledWith(CODES.join("\n"));
    expect(w.text()).toContain("Copiado");
    await press("Copiar");
    expect(w.text()).toContain("No se ha podido copiar.");

    const createObjectURL = vi.fn<(blob: Blob) => string>(() => "blob:codigos");
    URL.createObjectURL = createObjectURL;
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await press("Descargar");
    expect(click).toHaveBeenCalledTimes(1);
    expect(createObjectURL.mock.calls[0]![0].size).toBeGreaterThan(10 * 11);
    click.mockRestore();

    await w.get("input[type='checkbox']").setValue(true);
    await press("Terminar");
    expect(w.text()).toContain("Los anteriores ya no valen");
  });

  it("quitarlo exige la contraseña y un código, y cada error sale en su campo req('RF-AC-04')", async () => {
    security.getSecondFactor.mockResolvedValue(factor(true, 1));
    await show();
    expect(w.text()).toContain("Te queda 1 código de recuperación.");
    await press("Desactivar");
    expect(document.activeElement).toBe(field("Contraseña").element);
    await press("Cancelar");
    expect(document.activeElement?.id).toBe("security-factor");
    await press("Desactivar");
    await sendCode("", "");
    expect(security.disableSecondFactor).not.toHaveBeenCalled();
    security.disableSecondFactor.mockResolvedValueOnce(problem("contrasena-actual-incorrecta"));
    await sendCode("mala");
    expect(field("Contraseña").attributes("aria-invalid")).toBe("true");
    security.disableSecondFactor.mockResolvedValueOnce(problem("segundo-factor-incorrecto"));
    await sendCode();
    expect(field("Contraseña").attributes("aria-invalid")).toBeUndefined();
    expect(codeField().attributes("aria-invalid")).toBe("true");

    security.disableSecondFactor.mockResolvedValueOnce({ ok: true, data: null });
    security.getSecondFactor.mockResolvedValue(factor(false));
    await sendCode();
    expect(w.text()).toContain("Verificación en dos pasos desactivada");
    expect(button("Activar")).toBeDefined();
  });

  it("si ha cambiado en otra ventana, enseña cómo está ahora req('RF-AC-04')", async () => {
    security.prepareSecondFactor.mockResolvedValue(problem("segundo-factor-cambiado", 409));
    security.getSecondFactor.mockResolvedValue(factor(true, 10));
    await press("Activar");
    expect(w.get("[role='alert']").text()).toContain("ha cambiado en otra ventana");
    expect(button("Desactivar")).toBeDefined();
  });

  it("a medio enviar no se puede cancelar, y sin red no enseña cómo estaba req('RF-AC-04')", async () => {
    security.getSecondFactor.mockResolvedValue(factor(true, 3));
    await show();
    let answer: (result: unknown) => void = () => {};
    security.disableSecondFactor.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await press("Desactivar");
    await sendCode();
    await press("Cancelar");
    expect(field("Contraseña").element.value).toBe("mi-contrasena");

    security.getSecondFactor.mockResolvedValue({ ok: false, status: 0, offline: true });
    answer({ ok: true, data: null });
    await flushPromises();
    expect(w.text()).toContain("Verificación en dos pasos desactivada");
    expect(w.text()).not.toContain("Te quedan 3");
    expect(w.text()).toContain("No se ha podido comprobar la verificación en dos pasos.");
  });

  it("si no carga, lo dice y deja volver a intentarlo req('RF-AC-04') req('RNF-08')", async () => {
    security.getSecondFactor.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    await show();
    expect(w.text()).toContain("No se ha podido comprobar la verificación en dos pasos.");
    await press("Volver a intentarlo");
    expect(button("Activar")).toBeDefined();
  });
});

describe("Ajustes: sesiones abiertas (docs/11 §5.5)", () => {
  const rows = () => w.findAll("[aria-labelledby='security-sessions'] li").map((r) => r.text());
  const close = (device: string) =>
    w.get(`[aria-label='Cerrar la sesión de ${device}, activa hace 5 minutos']`);

  it("dice el dispositivo, la última actividad y cuál es esta req('RF-AC-02')", () => {
    expect(rows()[0]).toContain("Chrome en Android");
    expect(rows()[0]).toContain("Esta sesión");
    expect(rows()[0]).not.toContain("Cerrar");
    expect(rows()[1]).toContain("Firefox en Windows");
    expect(rows()[1]).toContain("Activa hace 5 minutos");
    expect(rows()[2]).toContain("Dispositivo desconocido");
  });

  it("cierra una sin preguntar, y las demás de una vez req('RF-AC-02')", async () => {
    security.closeSession.mockResolvedValue({ ok: true, data: null });
    security.getOpenSessions.mockResolvedValue({
      ok: true,
      data: { items: [SESSIONS[0], SESSIONS[2], openSession("s4", "Safari", "iPhone")] },
    });
    await close("Firefox en Windows").trigger("click");
    await flushPromises();
    expect(security.closeSession).toHaveBeenCalledWith("s2");
    expect(rows()).toHaveLength(3);
    expect(w.text()).toContain("Sesión cerrada.");
    expect(document.activeElement?.id).toBe("security-sessions");

    security.closeOtherSessions.mockResolvedValue({ ok: true, data: null });
    security.getOpenSessions.mockResolvedValue({ ok: true, data: { items: [SESSIONS[0]] } });
    await press("Cerrar todas las demás");
    expect(rows()).toHaveLength(1);
    expect(button("Cerrar todas las demás")).toBeUndefined();
  });

  it("la que ya estaba cerrada no es un error; sin red, sí req('RF-AC-02') req('RNF-08')", async () => {
    security.closeSession.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    await close("Firefox en Windows").trigger("click");
    await flushPromises();
    expect(w.get("[role='alert']").text()).toContain("No hay conexión.");
    security.closeSession.mockResolvedValueOnce(problem("sesion-no-encontrada", 404));
    await close("Firefox en Windows").trigger("click");
    await flushPromises();
    expect(w.find("[role='alert']").exists()).toBe(false);
    expect(w.text()).toContain("Sesión cerrada.");
  });

  it("si es esta la que se ha cerrado, va al acceso y lo dice req('RF-AC-02')", async () => {
    security.closeSession.mockResolvedValue(problem("no-autenticado", 401));
    await close("Firefox en Windows").trigger("click");
    await flushPromises();
    expect(useSessionStore().user).toBeNull();
    expect(sessionEnded.value).toBe(true);
  });
});
