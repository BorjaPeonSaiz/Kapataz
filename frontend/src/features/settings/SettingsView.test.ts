import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory } from "vue-router";

const api = vi.hoisted(() => ({ getUsage: vi.fn(), getVersion: vi.fn() }));
vi.mock("./api", () => api);

import { createAppRouter } from "@/app/router";
import { listenForInstall } from "@/features/pwa/install";
import { setTheme, THEME_KEY } from "@/lib/theme";
import { useSessionStore } from "@/stores/session";
import { PENDING_NOTICE, testUser } from "@/test/user";
import type { Usage } from "./api";
import SettingsView from "./SettingsView.vue";

const usage = (changes: Partial<Usage> = {}) => ({
  ok: true,
  data: {
    percent_used: 42,
    near_limit: false,
    limit_reached: false,
    period_end: "2027-01-01T00:00:00+01:00",
    used_tokens: 840_123,
    limit_tokens: 2_000_000,
    ...changes,
  },
});
let w: VueWrapper;

async function open(user = testUser()) {
  useSessionStore().user = user;
  w = mount(SettingsView, {
    global: { plugins: [createAppRouter(createMemoryHistory())] },
    attachTo: document.body,
  });
  await flushPromises();
}
const bar = () => w.get("[role='progressbar']");

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  localStorage.clear();
  api.getUsage.mockResolvedValue(usage());
  api.getVersion.mockResolvedValue("3f2a91c");
});
afterEach(() => {
  w?.unmount();
  setTheme("system");
});

it("ofrece instalar la app donde se puede, y ya no una vez instalada req('RF-MO-01')", async () => {
  await open();
  expect(w.text()).not.toContain("Instalar Kapataz");
  listenForInstall();
  window.dispatchEvent(new Event("beforeinstallprompt"));
  await flushPromises();
  expect(w.text()).toContain("Instalar Kapataz");
  window.dispatchEvent(new Event("appinstalled"));
  await flushPromises();
  expect(w.text()).not.toContain("Instalar Kapataz");
});

describe("Ajustes: uso de la IA (D5)", () => {
  it("enseña el porcentaje, cuándo se renueva y los tokens req('RF-UC-01')", async () => {
    await open();
    expect(bar().attributes("aria-valuenow")).toBe("42");
    expect(bar().attributes("aria-valuetext")).toBe("42 %");
    expect(w.text()).toContain("42 %");
    expect(w.text()).toContain("Se renueva el 1 de enero.");
    expect(w.text()).toContain("840.123 de 2.000.000 tokens");
    expect(w.text()).not.toContain("Te queda poco");
    expect(w.text()).not.toContain("demostración");
  });

  it("al 80 % avisa de que queda poco req('RF-UC-01')", async () => {
    api.getUsage.mockResolvedValue(usage({ percent_used: 80, near_limit: true }));
    await open();
    expect(w.text()).toContain("Te queda poco");
    expect(w.text()).toContain("Se renueva el 1 de enero.");
  });

  it("agotado, dice cuándo se renueva y qué se puede hacer; la barra no pasa de 100 req('RF-UC-01')", async () => {
    api.getUsage.mockResolvedValue(
      usage({ percent_used: 104, near_limit: true, limit_reached: true }),
    );
    await open();
    expect(bar().attributes("aria-valuenow")).toBe("100");
    expect(w.text()).toContain("Has usado toda la IA de este mes");
    expect(w.text()).toContain("Se renueva el 1 de enero. Mientras tanto puedes crear facturas");
    expect(w.text()).not.toContain("Te queda poco");
  });

  it("en la demostración dice que el límite es el mismo req('RF-UC-01') req('RF-CF-04')", async () => {
    await open(testUser({ space: "demo" }));
    expect(w.text()).toContain("Tu cuenta y la demostración comparten este límite.");
  });

  it("si no se puede cargar, lo dice y deja reintentar; el resto sigue req('RNF-08')", async () => {
    api.getUsage.mockResolvedValueOnce({ ok: false, status: 500 });
    await open();
    expect(w.get("[role='alert']").text()).toContain("No se ha podido cargar el uso de la IA.");
    expect(w.text()).toContain("Apariencia");
    await w.get("[role='alert'] button").trigger("click");
    await flushPromises();
    expect(bar().attributes("aria-valuenow")).toBe("42");
  });

  it("sin sesión, la cierra req('RNF-08')", async () => {
    api.getUsage.mockResolvedValue({ ok: false, status: 401 });
    await open();
    expect(useSessionStore().user).toBeNull();
  });
});

describe("Ajustes: apariencia (K18)", () => {
  const root = document.documentElement;
  const radio = (value: string) => w.get<HTMLInputElement>(`input[value='${value}']`);
  /** Lo que hace el navegador al cargar la página, antes de pintar. */
  const load = () => {
    delete root.dataset.theme;
    new Function(readFileSync(resolve(process.cwd(), "public/theme.js"), "utf8"))();
  };

  it("cambia al momento y al recargar sigue igual req('RNF-10')", async () => {
    await open();
    expect(radio("system").element.checked).toBe(true);
    for (const theme of ["dark", "light"]) {
      await radio(theme).setValue(true);
      expect(root.dataset.theme).toBe(theme);
      load();
      expect(root.dataset.theme).toBe(theme);
    }
    await radio("system").setValue(true);
    expect(root.dataset.theme).toBeUndefined();
    load();
    expect(root.dataset.theme).toBeUndefined();
  });

  it("un valor que no conoce no hace nada req('RNF-10')", () => {
    localStorage.setItem(THEME_KEY, "rosa");
    load();
    expect(root.dataset.theme).toBeUndefined();
  });

  it("index.html la aplica desde un fichero: la CSP no admite scripts en línea req('RNF-10')", () => {
    const html = readFileSync(resolve(process.cwd(), "index.html"), "utf8");
    expect(html.indexOf('<script src="/theme.js"></script>')).toBeGreaterThan(-1);
    expect(html).not.toMatch(/<script(?![^>]*\bsrc=)/);
  });
});

describe("Ajustes: seguridad", () => {
  it("lleva a cambiar la contraseña req('RF-AC-03')", async () => {
    await open();
    const link = w.findAll("a").find((a) => a.text().includes("Seguridad"))!;
    expect(link.attributes("href")).toBe("/ajustes/seguridad");
  });
});

describe("Ajustes: IA y versión", () => {
  it("el aviso de IA se puede releer, con la fecha en que se aceptó req('RNF-01')", async () => {
    await open();
    await w
      .findAll("button")
      .find((b) => b.text() === "Cómo usa Kapataz la IA")!
      .trigger("click");
    expect(w.text()).toContain("Claude, de Anthropic");
    expect(w.text()).toContain("Lo aceptaste el 30 de diciembre de 2026.");
  });

  it("si falta aceptarlo, lo dice req('RNF-01')", async () => {
    await open(testUser({ ai_notice: PENDING_NOTICE }));
    await w.get("button[aria-expanded]").trigger("click");
    expect(w.text()).toContain("Todavía no lo has aceptado.");
  });

  it("enseña la versión, y sin ella no deja un hueco infra('versión desplegada a la vista, ADR-032')", async () => {
    await open();
    expect(w.text()).toContain("Versión 3f2a91c");
    w.unmount();
    api.getVersion.mockResolvedValue(null);
    await open();
    expect(w.text()).not.toContain("Versión");
  });
});
