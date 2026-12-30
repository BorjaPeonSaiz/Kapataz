import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, type Router } from "vue-router";

const api = vi.hoisted(() => ({
  getRegistration: vi.fn(),
  logIn: vi.fn(),
  logInWithCode: vi.fn(),
  register: vi.fn(),
  verifyEmail: vi.fn(),
  requestPasswordReset: vi.fn(),
  resetPassword: vi.fn(),
}));
vi.mock("./api", () => api);
const post = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", async (original) => {
  const { api: client } = await original<typeof import("@/api/client")>();
  return { api: { ...client, POST: post } };
});
vi.mock("@/features/chat/ChatView.vue", () => ({ default: { template: "<main>Chat</main>" } }));

import App from "@/app/App.vue";
import { createAppRouter } from "@/app/router";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import { passwordWasReset, sessionEnded, typedEmail } from "./accessState";

const OK = { ok: true, data: null };
const fail = (type: string, status = 422, extra = {}) => ({
  ok: false,
  status,
  type: `/problemas/${type}`,
  ...extra,
});

let w: VueWrapper;
let router: Router;

async function open(path: string, user: ReturnType<typeof testUser> | null = null) {
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSessionStore();
  session.user = user;
  session.loaded = true;
  router = createAppRouter(createMemoryHistory());
  await router.push(path);
  w = mount(App, { global: { plugins: [pinia, router] }, attachTo: document.body });
  await flushPromises();
  return session;
}
const field = (label: string) => {
  const found = w.findAll("label").find((l) => l.text() === label);
  return w.get<HTMLInputElement>(`#${found!.attributes("for")}`);
};
const button = (text: string) => w.findAll("button").find((b) => b.text() === text)!;
const link = (text: string) => w.findAll("a").find((a) => a.text() === text)!;
async function submit() {
  await w.get("form").trigger("submit");
  await flushPromises();
}
const alertText = () => w.get("[role='alert']").text();
const inactive = (text: string) => button(text).attributes("aria-disabled") === "true";
/** Una pantalla que se carga bajo demanda tarda más que un turno de promesas. */
const arrive = (name: string) =>
  vi.waitFor(() => expect(router.currentRoute.value.name).toBe(name), { timeout: 5_000 });

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  typedEmail.value = "";
  passwordWasReset.value = sessionEnded.value = false;
  post.mockResolvedValue({ response: { ok: true } });
  api.getRegistration.mockResolvedValue({ ok: true, data: { open: true } });
});
afterEach(() => {
  w?.unmount();
  vi.useRealTimers();
});

describe("Acceso: demasiados intentos (docs/11 §5.3)", () => {
  async function blocked(retryAfter?: number) {
    await open("/acceso");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await field("Correo electrónico").setValue("ana@example.com");
    await field("Contraseña").setValue("la-que-no-es");
    api.logIn.mockResolvedValueOnce(fail("demasiados-intentos", 429, { retryAfter }));
    await submit();
  }

  it("dice cuánto hay que esperar y habilita el botón al acabar req('RF-AC-01')", async () => {
    await blocked(120);
    const text =
      "Demasiados intentos. Espera 2 minutos y vuelve a probar, o recupera la contraseña.";
    expect(alertText()).toBe(text);
    expect(inactive("Entrar")).toBe(true);

    // Con Intro tampoco se envía, y el texto no cambia cada segundo.
    vi.advanceTimersByTime(119_000);
    await submit();
    expect(api.logIn).toHaveBeenCalledTimes(1);
    expect(alertText()).toBe(text);

    vi.advanceTimersByTime(1_000);
    await flushPromises();
    expect(inactive("Entrar")).toBe(false);
    expect(w.find("[role='alert']").exists()).toBe(false);
  });

  it.each([
    [1, "1 segundo"],
    [45, "45 segundos"],
    [60, "1 minuto"],
    [61, "2 minutos"],
    [900, "15 minutos"],
    [undefined, "1 minuto"],
  ])("con %s segundos dice «%s» req('RF-AC-01')", async (seconds, expected) => {
    await blocked(seconds);
    expect(alertText()).toContain(`Espera ${expected} y`);
  });
});

describe("Acceso: entrar", () => {
  it("lleva al chat y olvida el correo escrito req('RF-AC-01')", async () => {
    const session = await open("/acceso");
    api.logIn.mockResolvedValue({ ok: true, data: "entered" });
    session.fetchMe = vi.fn(async () => {
      session.user = testUser();
      return true;
    });
    await field("Correo electrónico").setValue(" ana@example.com ");
    await field("Contraseña").setValue("una-contrasena-larga");
    await submit();
    expect(api.logIn).toHaveBeenCalledWith("ana@example.com", "una-contrasena-larga");
    await arrive("chat");
    expect(typedEmail.value).toBe("");
  });

  it("con datos malos o sin red, lo dice y deja volver a probar req('RF-AC-01') req('RNF-08')", async () => {
    await open("/acceso");
    await submit();
    expect(api.logIn).not.toHaveBeenCalled();
    expect(w.text()).toContain("Escribe tu correo electrónico.");
    await field("Correo electrónico").setValue("ana@example.com");
    await field("Contraseña").setValue("mala");
    api.logIn.mockResolvedValueOnce(fail("credenciales-incorrectas", 401));
    await submit();
    expect(alertText()).toContain("El correo o la contraseña no son correctos.");
    api.logIn.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    await submit();
    expect(alertText()).toContain("No hay conexión.");
    expect(inactive("Entrar")).toBe(false);
  });
});

describe("Acceso: el código (docs/11 §5.4)", () => {
  async function askForCode() {
    const session = await open("/acceso");
    session.fetchMe = vi.fn(async () => {
      session.user = testUser();
      return true;
    });
    api.logIn.mockResolvedValue({ ok: true, data: "code" });
    await field("Correo electrónico").setValue("ana@example.com");
    await field("Contraseña").setValue("una-contrasena-larga");
    await submit();
    return session;
  }

  it("tras la contraseña pide el código, y sin él no se entra req('RF-AC-04')", async () => {
    const session = await askForCode();
    expect(session.fetchMe).not.toHaveBeenCalled();
    expect(w.get("h1").text()).toBe("Escribe tu código");
    const code = field("Código de 6 cifras");
    expect(code.attributes("autocomplete")).toBe("one-time-code");
    expect(code.attributes("inputmode")).toBe("numeric");
    expect(document.activeElement).toBe(code.element);
    expect(w.text()).toContain("Desde aquí no se puede entrar. Escríbenos");

    await submit();
    expect(api.logInWithCode).not.toHaveBeenCalled();
    await code.setValue("123456");
    api.logInWithCode.mockResolvedValue({ ok: true, data: { recovery_codes_left: null } });
    await submit();
    expect(api.logInWithCode).toHaveBeenCalledWith("123456");
    await arrive("chat");
    expect(typedEmail.value).toBe("");
  });

  it("un código malo se dice en su campo y se vacía req('RF-AC-04')", async () => {
    await askForCode();
    await field("Código de 6 cifras").setValue("000000");
    api.logInWithCode.mockResolvedValue(fail("segundo-factor-incorrecto"));
    await submit();
    expect(field("Código de 6 cifras").attributes("aria-invalid")).toBe("true");
    expect(field("Código de 6 cifras").element.value).toBe("");
    expect(w.text()).toContain("Ese código no es correcto o ya se ha usado.");
  });

  it("si caduca, vuelve a la contraseña y lo dice req('RF-AC-04')", async () => {
    await askForCode();
    await field("Código de 6 cifras").setValue("123456");
    api.logInWithCode.mockResolvedValue(fail("segundo-factor-caducado", 401));
    await submit();
    expect(alertText()).toBe(
      "Se ha acabado el tiempo o los intentos. Vuelve a escribir tu contraseña.",
    );
    expect(document.activeElement).toBe(field("Contraseña").element);
    expect(field("Correo electrónico").element.value).toBe("ana@example.com");
    expect(field("Contraseña").element.value).toBe("");
  });

  it("con uno de recuperación dice cuántos quedan antes de seguir req('RF-AC-04')", async () => {
    await askForCode();
    await button("Usar un código de recuperación").trigger("click");
    await flushPromises();
    await field("Código de recuperación").setValue("ABCDE-FGHJK");
    api.logInWithCode.mockResolvedValue({ ok: true, data: { recovery_codes_left: 1 } });
    await submit();
    expect(w.get("main [role='status']").text()).toContain("Te queda 1");
    expect(router.currentRoute.value.name).toBe("login");
    await button("Continuar").trigger("click");
    await arrive("chat");
  });
});

describe("Recuperar la contraseña (docs/11 §5.1)", () => {
  it("lleva el correo ya escrito, sin ponerlo en la dirección req('RF-AC-03') req('RNF-01')", async () => {
    await open("/acceso");
    await field("Correo electrónico").setValue("ana@example.com");
    await link("He olvidado mi contraseña").trigger("click");
    await arrive("recover");
    await flushPromises();
    expect(field("Correo electrónico").element.value).toBe("ana@example.com");
    expect(router.currentRoute.value.fullPath).toBe("/recuperar");
  });

  it("responde siempre lo mismo y deja repetirlo al minuto req('RF-AC-03')", async () => {
    await open("/recuperar");
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    api.requestPasswordReset.mockResolvedValue(OK);
    await field("Correo electrónico").setValue(" ana@example.com");
    await submit();
    expect(w.get("main [role='status']").text()).toBe(
      "Si hay una cuenta con ese correo, te hemos enviado un enlace. Caduca en una hora.",
    );
    expect(inactive("Volver a enviarlo")).toBe(true);
    await button("Volver a enviarlo").trigger("click");
    expect(api.requestPasswordReset).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(60_000);
    await flushPromises();
    await button("Volver a enviarlo").trigger("click");
    await flushPromises();
    expect(api.requestPasswordReset.mock.calls).toEqual([["ana@example.com"], ["ana@example.com"]]);
    expect(inactive("Volver a enviarlo")).toBe(true);
  });

  it("un correo mal escrito se dice en su campo req('RF-AC-03')", async () => {
    await open("/recuperar");
    await submit();
    expect(w.text()).toContain("Escribe tu correo electrónico.");
    api.requestPasswordReset.mockResolvedValue(fail("email-no-valido"));
    await field("Correo electrónico").setValue("ana");
    await submit();
    expect(field("Correo electrónico").attributes("aria-invalid")).toBe("true");
    expect(w.text()).toContain("El correo electrónico no es válido.");
  });
});

describe("Vuelta al acceso con la sesión terminada", () => {
  it("dice por qué se está aquí, una sola vez req('RNF-08')", async () => {
    sessionEnded.value = true;
    await open("/acceso");
    expect(w.get("main [role='status']").text()).toBe(
      "Tu sesión se ha cerrado. Entra de nuevo para continuar.",
    );
    w.unmount();
    expect(sessionEnded.value).toBe(false);
  });

  /** Pierde la sesión en una página, y vuelve a entrar quien se diga. */
  async function loseAndEnter(userId: string) {
    const session = await open("/ajustes?origen=menu", testUser());
    session.clear();
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("login"));
    api.logIn.mockResolvedValue({ ok: true, data: "entered" });
    session.fetchMe = vi.fn(async () => {
      session.user = testUser({ user_id: userId });
      return true;
    });
    await field("Correo electrónico").setValue("ana@example.com");
    await field("Contraseña").setValue("una-contrasena-larga");
    await submit();
    await vi.waitFor(() => expect(router.currentRoute.value.name).not.toBe("login"));
    return router.currentRoute.value.fullPath;
  }

  it("S7-06: al entrar de nuevo vuelve a la página en la que estaba req('RNF-08')", async () => {
    expect(await loseAndEnter(testUser().user_id)).toBe("/ajustes?origen=menu");
  });

  it("S7-06: si entra otra persona, va al chat req('RNF-08') req('RN-10')", async () => {
    expect(await loseAndEnter("otra")).toBe("/");
  });
});

describe("Elegir otra contraseña con el enlace (docs/11 §5.1)", () => {
  it("la guarda, cierra lo que hubiera abierto y vuelve al acceso sin entrar req('RF-AC-03')", async () => {
    // El enlace se abre en un navegador con la sesión abierta.
    const session = await open("/restablecer?token=t0k3n", testUser());
    api.resetPassword.mockResolvedValue(OK);
    await field("Contraseña nueva").setValue("una-contrasena-larga");
    await submit();
    expect(api.resetPassword).toHaveBeenCalledWith("t0k3n", "una-contrasena-larga");
    await arrive("login");
    await flushPromises();
    expect(session.user).toBeNull();
    // Puede ser la de otra persona, que el servidor no ha cerrado: se cierra también allí.
    expect(post).toHaveBeenCalledWith("/api/auth/logout", expect.anything());
    expect(session.logoutPending).toBe(false);
    expect(w.get("main [role='status']").text()).toBe("Contraseña cambiada. Entra con la nueva.");
  });

  it("una contraseña débil no pierde el formulario req('RF-AC-03')", async () => {
    await open("/restablecer?token=t0k3n");
    api.resetPassword.mockResolvedValue(fail("contrasena-debil"));
    await field("Contraseña nueva").setValue("corta");
    await submit();
    expect(field("Contraseña nueva").attributes("aria-invalid")).toBe("true");
    expect(w.text()).toContain("La contraseña es demasiado débil.");
  });

  it.each([
    ["que ya no vale", "/restablecer?token=viejo"],
    ["sin token", "/restablecer"],
  ])("un enlace %s ofrece pedir otro req('RF-AC-03')", async (_, path) => {
    await open(path);
    api.resetPassword.mockResolvedValue(fail("enlace-no-valido", 400));
    if (path.includes("token")) {
      await field("Contraseña nueva").setValue("una-contrasena-larga");
      await submit();
    }
    expect(alertText()).toBe("Este enlace ya no sirve. Pide otro.");
    expect(link("Pedir otro enlace").attributes("href")).toBe("/recuperar");
    expect(w.find("form").exists()).toBe(false);
  });
});

describe("Registro (docs/11 §5.2)", () => {
  async function fill() {
    await field("Correo electrónico").setValue("ana@example.com");
    await field("Contraseña").setValue("una-contrasena-larga");
    await submit();
  }

  it("abierto, no dice si el correo ya tenía cuenta req('RF-AC-01')", async () => {
    await open("/registro");
    api.register.mockResolvedValue(OK);
    expect(w.find("[data-testid='registration-closed']").exists()).toBe(false);
    await fill();
    expect(w.get("main [role='status']").text()).toContain("Si ese correo no tenía ya una cuenta");
  });

  it("cerrado, lo dice arriba y deja enviar igual req('RN-13')", async () => {
    api.getRegistration.mockResolvedValue({ ok: true, data: { open: false } });
    await open("/registro");
    api.register.mockResolvedValue(OK);
    expect(w.get("[data-testid='registration-closed']").text()).toContain(
      "El registro está cerrado",
    );
    await fill();
    expect(w.text()).toContain("Si tu correo está habilitado, te hemos enviado un enlace.");
  });

  it("si no se puede saber si está abierto, no estorba req('RNF-08')", async () => {
    api.getRegistration.mockResolvedValue({ ok: false, status: 500 });
    await open("/registro");
    expect(w.find("[role='alert']").exists()).toBe(false);
    api.register.mockResolvedValue(fail("contrasena-debil"));
    await fill();
    expect(field("Contraseña").attributes("aria-invalid")).toBe("true");
  });
});

describe("Confirmar el correo (docs/11 §5.2)", () => {
  it("no confirma nada al abrir el enlace: pide la contraseña del registro req('RF-AC-01')", async () => {
    await open("/verificar-email?token=t0k3n");
    expect(api.verifyEmail).not.toHaveBeenCalled();
    api.verifyEmail.mockResolvedValueOnce(fail("contrasena-del-registro-incorrecta"));
    await field("Contraseña").setValue("otra");
    await submit();
    expect(w.text()).toContain("Si no te has registrado tú, cierra esta página.");

    api.verifyEmail.mockResolvedValueOnce(OK);
    await field("Contraseña").setValue("una-contrasena-larga");
    await submit();
    expect(api.verifyEmail).toHaveBeenLastCalledWith("t0k3n", "una-contrasena-larga");
    expect(w.get("main [role='status']").text()).toBe("Correo confirmado. Ya puedes entrar.");
    // El botón ya no está: el foco va al resultado.
    expect(document.activeElement).toBe(w.get("main [role='status']").element);
    expect(link("Entrar").attributes("href")).toBe("/acceso");
  });

  it("un enlace que ya no vale, o que falta, lleva al registro req('RF-AC-01')", async () => {
    await open("/verificar-email?token=viejo");
    api.verifyEmail.mockResolvedValue(fail("enlace-no-valido", 400));
    await field("Contraseña").setValue("una-contrasena-larga");
    await submit();
    expect(alertText()).toContain("Este enlace ya no sirve.");
    expect(link("Registrarme otra vez").attributes("href")).toBe("/registro");
    w.unmount();

    await open("/verificar-email");
    expect(alertText()).toContain("Falta el enlace de confirmación.");
  });
});
