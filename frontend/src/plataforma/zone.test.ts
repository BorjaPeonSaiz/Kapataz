import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { enableAutoUnmount, flushPromises } from "@vue/test-utils";

// El cliente toma `fetch` al crearse: se sustituye antes de importarlo.
const server = vi.hoisted(() => {
  const holder: { fetch?: (r: Request | string) => Promise<Response> } = {};
  globalThis.fetch = ((r: Request | string) => holder.fetch!(r)) as typeof fetch;
  return holder;
});
import { PROBLEM } from "@/api/problem";
import { online } from "@/lib/online";
import { parsePrice, parseTokens } from "./format";
import { createZoneI18n } from "./i18n";
import PlatformApp from "./PlatformApp.vue";
import { problemKey } from "./problem";
import { admin, ended, sessionUsed } from "./session";
import {
  account,
  calls,
  fetchServer,
  openZone,
  overview,
  problem,
  replies,
  resetServer,
  settings,
  writes,
} from "./testing";

server.fetch = fetchServer;
enableAutoUnmount(afterEach);

beforeEach(() => {
  resetServer();
  admin.value = null;
  ended.value = false;
  online.value = true;
  document.cookie = "kapataz_csrf=app";
  document.cookie = "kapataz_platform_csrf=zona";
});

const open = (path = "/") => openZone(path, PlatformApp);
const noSession = problem("no-encontrado", 404);

describe("Acceso a la zona (docs/11 §12)", () => {
  it("sin sesión solo se ve el acceso y no se pide ningún dato req('RF-SA-01')", async () => {
    replies["GET /session"] = noSession;
    const z = await open("/cuentas");
    expect(z.router.currentRoute.value.name).toBe("entry");
    expect(z.w.find("nav").exists()).toBe(false);
    expect(new Set(calls.map((c) => c.path))).toEqual(new Set(["/session"]));
  });

  it("entra con los tres datos y el CSRF de la app req('RF-SA-01')", async () => {
    replies["GET /session"] = noSession;
    const z = await open();
    await z.fill("Correo electrónico", "admin@example.com");
    await z.fill("Contraseña", "una contraseña larga");
    await z.fill("Código de tu app", "123 456");
    resetServer();
    replies["POST /session"] = () => ({ status: 204 });
    await z.click("Entrar");
    const entry = calls.find((c) => c.method === "POST")!;
    expect(entry.body).toEqual({
      email: "admin@example.com",
      password: "una contraseña larga",
      code: "123456",
    });
    expect(entry.csrf).toBe("app");
    expect(z.router.currentRoute.value.name).toBe("overview");
    expect(z.w.text()).toContain("admin@example.com");
  });

  it("cualquier fallo dice lo mismo, y el código se borra req('RF-SA-01')", async () => {
    replies["GET /session"] = noSession;
    const z = await open();
    for (const fail of [noSession, problem("demasiados-intentos", 429), problem("x", 500)]) {
      replies["POST /session"] = fail;
      await z.fill("Correo electrónico", "admin@example.com");
      await z.fill("Contraseña", "otra");
      await z.fill("Código de tu app", "123456");
      await z.click("Entrar");
      expect(z.w.get('[role="alert"]').text()).toBe("No se ha podido entrar.");
      expect((z.w.findAll("input")[2]!.element as HTMLInputElement).value).toBe("");
    }
  });

  it("si la sesión se acaba, los datos se van de la pantalla req('RF-SA-01')", async () => {
    const z = await open("/cuentas");
    expect(z.w.text()).toContain("ana@example.com");
    replies["GET /session"] = noSession;
    replies["GET /accounts"] = noSession;
    await z.click("Buscar");
    await flushPromises();
    expect(z.router.currentRoute.value.name).toBe("entry");
    expect(z.w.text()).not.toContain("ana@example.com");
    expect(z.w.text()).toContain("La sesión se ha cerrado. Entra de nuevo.");
  });

  it("tras 30 minutos sin uso se va sola, sin que nadie pulse nada req('RF-SA-01')", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    try {
      const z = await open("/cuentas");
      await vi.advanceTimersByTimeAsync(29 * 60_000);
      expect(z.w.text()).toContain("ana@example.com");
      replies["GET /session"] = noSession;
      await vi.advanceTimersByTimeAsync(2 * 60_000);
      await flushPromises();
      expect(z.w.text()).not.toContain("ana@example.com");
      expect(z.w.text()).toContain("La sesión se ha cerrado. Entra de nuevo.");
    } finally {
      vi.useRealTimers();
    }
  });

  it("a las 8 horas se va aunque se haya usado hace poco, al volver a la página req('RF-SA-01')", async () => {
    const z = await open("/cuentas");
    vi.useFakeTimers({ toFake: ["Date"] });
    try {
      vi.setSystemTime(Date.parse(admin.value!.expires_at));
      sessionUsed();
      replies["GET /session"] = noSession;
      document.dispatchEvent(new Event("visibilitychange"));
      await flushPromises();
      expect(z.w.text()).not.toContain("ana@example.com");
    } finally {
      vi.useRealTimers();
    }
  });

  it("si se sale en otra pestaña, esta también quita los datos req('RF-SA-01')", async () => {
    const z = await open("/cuentas");
    replies["GET /session"] = noSession;
    const other = new BroadcastChannel("kapataz-administracion");
    other.postMessage("left");
    await vi.waitFor(() => expect(z.w.text()).not.toContain("ana@example.com"));
    other.close();
  });

  it("«Salir» cierra la sesión con el CSRF de la zona req('RF-SA-01')", async () => {
    const z = await open();
    replies["DELETE /session"] = () => ({ status: 204 });
    replies["GET /session"] = noSession;
    await z.click("Salir");
    expect(writes()).toMatchObject([{ method: "DELETE", path: "/session", csrf: "zona" }]);
    expect(z.router.currentRoute.value.name).toBe("entry");
    expect(z.w.text()).not.toContain("La sesión se ha cerrado");
  });
});

describe("Resumen", () => {
  it("enseña el gasto frente al tope, las cuentas y que no hay avisos req('RF-SA-03')", async () => {
    const z = await open();
    expect(z.w.get('[data-testid="spend"]').text()).toMatch(/^2,50\sUS\$$/);
    expect(z.w.text()).toContain("500.000 de 50.000.000 tokens");
    expect(z.w.text()).toContain("No hay ningún aviso.");
  });

  it("avisa de lo que falta, con el enlace a su sección req('RF-SA-02') req('RF-SA-08')", async () => {
    replies["GET /overview"] = () => ({
      body: overview({
        opus_to_review: "claude-opus-6",
        cost: { tokens: 1, dollars: "1.00", percent_used: 100, models_without_price: ["viejo"] },
      }),
    });
    replies["GET /settings"] = () => ({
      body: settings({ support_email: null, claude_model: null }),
    });
    const text = (await open()).w.text();
    expect(text).toContain("Se ha llegado al tope de IA");
    expect(text).toContain("Hay un Opus nuevo: claude-opus-6");
    expect(text).toContain("No hay ningún modelo puesto");
    expect(text).toContain("Falta la dirección de soporte");
    expect(text).toContain("no tienen precio: viejo");
    expect(text).toContain("Ir a Soporte");
  });

  it("sin los datos dice el fallo y deja reintentar req('RNF-11')", async () => {
    replies["GET /overview"] = problem("error-interno", 500);
    const z = await open();
    expect(z.w.text()).toContain("No se han podido cargar los datos.");
    replies["GET /overview"] = () => ({ body: overview() });
    await z.click("Volver a intentarlo");
    expect(z.w.find('[data-testid="spend"]').exists()).toBe(true);
  });
});

describe("Todo cambio pasa por la hoja «Antes / Después»", () => {
  it("subir un límite pide el código; bajarlo, no req('RF-SA-03')", async () => {
    replies["PUT /settings/ai_account_token_limit"] = (c) => ({
      body: settings({ ai_account_token_limit: Number((c.body as { value: string }).value) }),
    });
    const z = await open("/ia");
    const change = async (value: string) => {
      await z.fill("Límite de IA al mes por cuenta", value);
      const form = z.w
        .findAll("form")
        .find((f) => f.text().includes("Límite de IA al mes por cuenta"))!;
      await form.trigger("submit");
    };
    await change("1.000.000");
    expect(z.sheet().get('[data-testid="before"]').text()).toBe("2.000.000 tokens");
    expect(z.sheet().get('[data-testid="after"]').text()).toBe("1.000.000 tokens");
    expect(z.sheet().text()).toContain("de las 3 que hay");
    expect(z.sheet().text()).not.toContain("Código de tu app");
    expect(writes()).toEqual([]);
    await z.confirm();
    expect(writes()[0]!.body).toEqual({ value: "1000000", code: null, legal_closed: false });
    expect(z.sheet().exists()).toBe(false);

    await change("3000000");
    await z.confirm();
    expect(z.sheet().text()).toContain("Escribe el código de 6 cifras.");
    expect(writes()).toHaveLength(1);
    await z.fill("Código de tu app", "123456");
    await z.confirm();
    expect(writes()[1]!.body).toMatchObject({ value: "3000000", code: "123456" });
  });

  it("si solo el servidor sabe que hace falta el código, lo pide entonces req('RF-SA-03')", async () => {
    const z = await open("/cuentas");
    await z.click("Ver");
    await z.check("Uno propio");
    await z.fill("Tokens al mes", "9000000");
    await z.click("Cambiar el límite");
    expect(z.sheet().text()).not.toContain("Código de tu app");
    const path = `PUT /accounts/${account().id}/ai-limit`;
    replies[path] = problem("codigo-de-confirmacion-incorrecto");
    await z.confirm();
    expect(z.sheet().text()).toContain("Este cambio sube el límite: escribe el código.");
    await z.fill("Código de tu app", "111111");
    await z.confirm();
    expect(z.sheet().text()).toContain("El código no vale o ya se ha usado.");
    replies[path] = () => ({ status: 204 });
    await z.fill("Código de tu app", "222222");
    await z.confirm();
    expect(writes().at(-1)!.body).toEqual({ tokens: 9000000, code: "222222" });
    expect(z.w.text()).toContain("Límite cambiado: ana@example.com.");
  });

  it("con demasiados códigos fallados hay que esperar req('RF-SA-01')", async () => {
    replies["PUT /settings/support_email"] = problem("demasiados-intentos", 429, {
      "Retry-After": "60",
    });
    const z = await open("/soporte");
    await z.click("Quitar");
    await z.fill("Código de tu app", "123456");
    await z.confirm();
    expect(z.sheet().text()).toContain("Espera 1 minuto.");
    await z.fill("Código de tu app", "123456");
    await z.confirm();
    expect(writes()).toHaveLength(1);
  });

  it("sin conexión no se escribe nada req('RF-MO-03')", async () => {
    const z = await open("/soporte");
    online.value = false;
    await flushPromises();
    expect(z.w.text()).toContain("Sin conexión: puedes mirar, pero no cambiar nada.");
    await z.button("Quitar").trigger("click");
    expect(z.sheet().exists()).toBe(false);
    expect(writes()).toEqual([]);
  });
});

describe("IA", () => {
  it("activar un modelo pide precios, revisión y código req('RF-SA-02')", async () => {
    replies["GET /settings"] = () => ({
      body: settings({
        opus_to_review: "claude-opus-6",
        opus_released_at: "2026-12-30T00:00:00Z",
      }),
    });
    const z = await open("/ia");
    await z.click("Activar");
    expect(z.sheet().exists()).toBe(false);
    expect(z.w.text()).toContain("Escribe un precio mayor que cero.");
    await z.fill("Entrada", "5");
    await z.fill("Salida", "25");
    await z.fill("Escritura de caché", "6,25");
    await z.fill("Lectura de caché", "0,5");
    await z.click("Activar");
    expect(z.sheet().text()).toContain("hay que repetir la evaluación");
    await z.fill("Código de tu app", "123456");
    await z.confirm();
    expect(writes()).toEqual([]);
    await z.check("He mirado su retención de datos y lo que cambia");
    replies["POST /models/activate"] = () => ({
      body: settings({ claude_model: "claude-opus-6", previous_claude_model: "claude-opus-5" }),
    });
    await z.confirm();
    expect(writes()[0]!.body).toEqual({
      name: "claude-opus-6",
      prices: { input: "5", output: "25", cache_creation: "6.25", cache_read: "0.5" },
      reviewed: true,
      code: "123456",
    });
    expect(z.w.get('[data-testid="model"]').text()).toBe("claude-opus-6");
    expect(z.button("Volver al anterior (claude-opus-5)").exists()).toBe(true);
  });

  it("vuelve al modelo anterior con el código req('RF-SA-02')", async () => {
    replies["GET /settings"] = () => ({
      body: settings({ previous_claude_model: "claude-opus-4-8" }),
    });
    replies["POST /models/revert"] = () => ({
      body: settings({ claude_model: "claude-opus-4-8" }),
    });
    const z = await open("/ia");
    await z.click("Volver al anterior (claude-opus-4-8)");
    await z.fill("Código de tu app", "123456");
    await z.confirm();
    expect(writes()).toMatchObject([{ path: "/models/revert", body: { code: "123456" } }]);
    expect(z.w.text()).toContain("La IA usa otra vez claude-opus-4-8.");
  });
});

describe("Plazos", () => {
  it("no dejan bajar de 7 días y dicen a quién no afectan req('RF-SA-03')", async () => {
    const z = await open("/plazos");
    const form = z.w.findAll("form")[0]!;
    await form.get("input").setValue("6");
    await form.trigger("submit");
    expect(z.sheet().exists()).toBe(false);
    expect(z.w.text()).toContain("Escribe un número entre 7 y 365.");
    await form.get("input").setValue("20");
    await form.trigger("submit");
    expect(z.sheet().text()).toContain("15 días");
    expect(z.sheet().text()).toContain("No cambia las cuentas que ya estén en ese plazo");
  });
});

describe("Registro", () => {
  it("abrirlo exige los pendientes legales y el código req('RF-SA-07') req('RN-13')", async () => {
    replies["GET /settings"] = () => ({ body: settings({ support_email: null }) });
    replies["PUT /settings/registration_open"] = () => ({
      body: settings({ registration_open: true }),
    });
    const z = await open("/registro");
    await z.click("Abrir el registro");
    expect(z.sheet().findAll("li")).toHaveLength(6);
    expect(z.sheet().text()).toContain("Falta la dirección de soporte");
    await z.fill("Código de tu app", "123456");
    await z.confirm();
    expect(writes()).toEqual([]);
    await z.check("No queda ningún pendiente legal");
    await z.confirm();
    expect(writes()[0]!.body).toEqual({ value: "true", code: "123456", legal_closed: true });
    expect(z.w.get('[data-testid="registration-state"]').text()).toContain("Abierto");
  });

  it("cerrarlo no pide nada más req('RF-SA-07')", async () => {
    replies["GET /settings"] = () => ({ body: settings({ registration_open: true }) });
    replies["PUT /settings/registration_open"] = () => ({ body: settings() });
    const z = await open("/registro");
    await z.click("Cerrar el registro");
    expect(z.sheet().text()).not.toContain("Código de tu app");
    await z.confirm();
    expect(writes()[0]!.body).toEqual({ value: "false", code: null, legal_closed: false });
  });

  it("si la lista no se puede recargar, lo dice y no enseña la de antes req('RF-SA-07')", async () => {
    const row = { id: "e1", email: "luis@example.com", created_at: "2027-01-01T00:00:00Z" };
    replies["GET /allowed-emails"] = () => ({ body: { items: [row] } });
    replies["DELETE /allowed-emails/e1"] = () => ({ status: 204 });
    const z = await open("/registro");
    replies["GET /allowed-emails"] = problem("error-interno", 500);
    await z.click("Quitar");
    await z.confirm();
    expect(z.w.findAll("li")).toHaveLength(0);
    expect(z.w.text()).toContain("No se han podido cargar los datos.");
  });

  it("habilita y quita correos req('RF-SA-07')", async () => {
    const row = { id: "e1", email: "luis@example.com", created_at: "2027-01-01T00:00:00Z" };
    const z = await open("/registro");
    replies["POST /allowed-emails"] = () => ({ status: 201, body: { id: "e1" } });
    replies["GET /allowed-emails"] = () => ({ body: { items: [row] } });
    await z.fill("Correo electrónico", "luis@example.com");
    await z.click("Habilitar");
    await z.confirm();
    expect(z.w.text()).toContain("Habilitado: luis@example.com.");
    replies["DELETE /allowed-emails/e1"] = () => ({ status: 204 });
    await z.click("Quitar");
    await z.confirm();
    expect(writes().map((c) => `${c.method} ${c.path}`)).toEqual([
      "POST /allowed-emails",
      "DELETE /allowed-emails/e1",
    ]);
  });
});

describe("Cuentas", () => {
  it("busca, pagina y crea una de cortesía req('RF-SA-03') req('RF-SA-04')", async () => {
    replies["GET /accounts"] = (_c, url) => ({
      body: url.searchParams.get("cursor")
        ? { items: [account({ id: "2", email: "eva@example.com" })], next_cursor: null }
        : { items: [account()], next_cursor: "sig" },
    });
    const z = await open("/cuentas");
    await z.click("Ver más");
    expect(z.w.text()).toContain("ana@example.com");
    expect(z.w.text()).toContain("eva@example.com");

    await z.fill("Correo", "nueva@example.com");
    await z.fill("Contraseña", "una contraseña larga");
    await z.click("Crear cuenta de cortesía");
    expect(z.sheet().text()).toContain("nueva@example.com");
    expect(z.sheet().text()).not.toContain("una contraseña larga");
    await z.confirm();
    expect(writes()).toEqual([]);
    replies["POST /accounts"] = problem("email-ya-registrado", 409);
    await z.fill("Código de tu app", "111111");
    await z.confirm();
    expect(z.sheet().text()).toContain("Ese correo ya tiene una cuenta.");
    replies["POST /accounts"] = () => ({ status: 201, body: { id: "3" } });
    await z.fill("Código de tu app", "222222");
    await z.confirm();
    expect(z.w.text()).toContain("Cuenta de cortesía creada: nueva@example.com.");

    replies["GET /accounts"] = (_c, url) => ({
      body: { items: [], next_cursor: null, q: url.searchParams.get("search") },
    });
    await z.fill("Buscar por correo", "nadie");
    await z.click("Buscar");
    expect(z.w.text()).toContain("Ninguna cuenta tiene «nadie» en su correo.");
    replies["GET /accounts"] = () => ({ body: { items: [account()], next_cursor: null } });
    await z.click("Ver todas");
    expect(z.w.text()).toContain("ana@example.com");
  });

  it("al cambiar un límite, la fila cambia en su sitio y el foco vuelve a ella req('RF-SA-03')", async () => {
    const eva = account({ id: "2", email: "eva@example.com" });
    replies["GET /accounts"] = (_c, url) => {
      if (url.searchParams.get("search"))
        return {
          body: { items: [{ ...eva, limit_tokens: 1000, has_own_limit: true }], next_cursor: null },
        };
      return {
        body: url.searchParams.get("cursor")
          ? { items: [eva], next_cursor: null }
          : { items: [account()], next_cursor: "sig" },
      };
    };
    replies["PUT /accounts/2/ai-limit"] = () => ({ status: 204 });
    const z = await open("/cuentas");
    await z.click("Ver más");
    await z.click("Ver");
    await z.click("Cambiar el límite");
    expect(z.w.text()).toContain("Es el valor que ya tiene.");
    await z.check("Uno propio");
    expect(z.w.text()).not.toContain("Es el valor que ya tiene.");
    await z.fill("Tokens al mes", "1000");
    await z.click("Cambiar el límite");
    await z.confirm();
    const rows = z.w.findAll("tbody tr").map((r) => r.text());
    expect(rows).toHaveLength(2);
    expect(rows[1]).toContain("1000");
    expect(document.activeElement?.id).toBe("ver-2");
  });
});

describe("Cambios", () => {
  const change = {
    id: "1",
    occurred_at: "2027-01-01T10:00:00Z",
    admin_email: null,
    setting: null,
    subject_id: null,
    old_value: null,
    new_value: null,
  };
  it("dice fecha, autor, qué, antes y después req('RF-SA-06')", async () => {
    replies["GET /changes"] = () => ({
      body: {
        items: [
          {
            ...change,
            action: "setting_changed",
            setting: "registration_open",
            admin_email: "admin@example.com",
            old_value: "false",
            new_value: "true",
          },
          { ...change, id: "2", action: "account_limit_changed", new_value: "3000000" },
          { ...change, id: "3", action: "admin_created" },
        ],
        next_cursor: null,
      },
    });
    const z = await open("/cambios");
    const rows = z.w.findAll("tbody tr").map((r) => r.findAll("th, td").map((c) => c.text()));
    expect(rows[0]!.slice(1)).toEqual(["Registro", "Cerrado", "Abierto", "admin@example.com"]);
    expect(rows[1]!.slice(1)).toEqual([
      "Límite de IA de una cuenta",
      "El de la plataforma",
      "3.000.000 tokens",
      "Servidor",
    ]);
    expect(rows[2]!.slice(1)).toEqual(["Superadministrador creado", "—", "—", "Servidor"]);
  });
});

describe("Textos y formatos", () => {
  const i18n = createZoneI18n().global;

  it("cada problema de la zona tiene su mensaje req('RNF-11')", () => {
    const source = readFileSync(
      resolve(process.cwd(), "../backend/src/kapataz/api/platform_problems.py"),
      "utf8",
    );
    const slugs = [...source.matchAll(/^ {4}"([a-z-]+)": \(/gm)].map((m) => m[1]);
    expect(slugs.length).toBe(10);
    // El primero nunca sale con su nombre, y el otro es del servidor (kapataz-admin).
    const never = ["sin-acceso-a-la-plataforma", "superadministrador-ya-existe"];
    const types = [
      ...slugs.filter((s) => !never.includes(s!)).map((s) => `/problemas/${s}`),
      PROBLEM.tooManyAttempts,
      PROBLEM.emailTaken,
      PROBLEM.invalidEmail,
      PROBLEM.weakPassword,
      PROBLEM.invalidData,
    ];
    for (const type of types) {
      const key = problemKey({ ok: false, status: 422, type });
      expect(key, type).not.toBe("problem.unknown");
      expect(i18n.te(key), key).toBe(true);
    }
  });

  it("todo lo que apunta el servidor en «Cambios» tiene nombre req('RF-SA-06')", () => {
    const dir = resolve(process.cwd(), "../backend/alembic/versions");
    const source = readFileSync(`${dir}/20261228_0036_superadministracion.py`, "utf8");
    const actions = new Set(
      [...source.matchAll(/platform_core_record\(\s*[^,]+,\s*'([a-z_]+)'/g)].map((m) => m[1]),
    );
    expect(actions.size).toBeGreaterThan(8);
    actions.delete("setting_changed");
    for (const action of actions) expect(i18n.te(`changes.action.${action}`), action).toBe(true);
  });

  it("lee los límites y los precios sin pasar por float req('RF-SA-03') req('RF-SA-02')", () => {
    expect(parseTokens("2.000.000")).toBe(2_000_000);
    expect(parseTokens("2 000 000")).toBe(2_000_000);
    for (const bad of ["", "0", "-1", "1,5", "1e6", "9".repeat(17)]) {
      expect(parseTokens(bad), bad).toBeNull();
    }
    expect(parsePrice("6,25")).toBe("6.25");
    for (const bad of ["", "-1", "1.23456", "12345", "0", "0,00"]) {
      expect(parsePrice(bad), bad).toBeNull();
    }
  });
});
