import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { createI18n } from "vue-i18n";
import { spaceChanged } from "@/api/space";
import esES from "@/i18n/es-ES";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import App from "./App.vue";

const stub = { template: "<div />" };
const auth = { requiresAuth: true };

/** jsdom no trae matchMedia: aquí se decide si la pantalla es ancha (≥ 640 px). */
function screen(wide: boolean) {
  vi.stubGlobal(
    "matchMedia",
    (query: string) =>
      ({
        matches: wide,
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }) as unknown as MediaQueryList,
  );
}

async function mountAt(path: string, { wide = true, space = "own" as "own" | "demo" } = {}) {
  screen(wide);
  setActivePinia(createPinia());
  const session = useSessionStore();
  session.user = testUser({ space });
  session.loaded = true;
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "chat", component: stub, meta: auth },
      { path: "/documentos", name: "documents", component: stub, meta: auth },
      { path: "/documentos/:id", name: "document-review", component: stub, meta: auth },
      { path: "/presupuestos", name: "quotes", component: stub, meta: auth },
      { path: "/presupuestos/:id", name: "quote", component: stub, meta: auth },
      { path: "/presupuestos/:id/facturar", name: "quote-billing", component: stub, meta: auth },
      { path: "/catalogo", name: "catalog", component: stub, meta: auth },
      { path: "/facturas", name: "invoices", component: stub, meta: auth },
      { path: "/facturas/:id", name: "invoice", component: stub, meta: auth },
      { path: "/facturas/:id/corregir", name: "invoice-correct", component: stub, meta: auth },
      { path: "/mis-datos", name: "profile", component: stub, meta: auth },
      { path: "/compras", name: "purchases", component: stub, meta: auth },
      { path: "/acceso", name: "login", component: stub },
    ],
  });
  await router.push(path);
  const i18n = createI18n({ legacy: false, locale: "es-ES", messages: { "es-ES": esES } });
  const w = mount(App, { global: { plugins: [router, i18n] }, attachTo: document.body });
  await flushPromises();
  return w;
}

const more = (w: Awaited<ReturnType<typeof mountAt>>) => w.get("nav button[aria-haspopup='menu']");
async function menuItems(w: Awaited<ReturnType<typeof mountAt>>) {
  await more(w).trigger("click");
  return w.findAll("[role='menuitem']").map((i) => i.text());
}

afterEach(() => {
  vi.unstubAllGlobals();
  spaceChanged.value = false;
  document.body.innerHTML = "";
});

describe("Cabecera de navegación", () => {
  it("aparece en las rutas con sesión req('RNF-10')", async () => {
    const w = await mountAt("/");
    expect(w.find("header").exists()).toBe(true);
    expect(w.get("nav").attributes("aria-label")).toBe("Principal");
  });

  it("no aparece en el acceso req('RNF-10')", async () => {
    const w = await mountAt("/acceso");
    expect(w.find("header").exists()).toBe(false);
    expect(w.find("nav").exists()).toBe(false);
  });

  it("en pantalla ancha enlaza al chat, Documentos, Presupuestos y Facturas, y lleva «Más» req('RNF-10') req('RF-FA-01')", async () => {
    const w = await mountAt("/");
    const links = w.findAll("nav a");
    expect(links.map((a) => a.text())).toEqual(["Chat", "Documentos", "Presupuestos", "Facturas"]);
    expect(links.map((a) => a.attributes("href"))).toEqual([
      "/",
      "/documentos",
      "/presupuestos",
      "/facturas",
    ]);
    for (const a of links) expect(a.classes()).toContain("min-h-11");
    expect(more(w).text()).toBe("Más");
    expect(await menuItems(w)).toEqual(["Compras", "Mis datos", "Demostración"]);
  });

  it("CA-FA-01, E7: en el móvil Documentos va dentro de «Más» req('RNF-10')", async () => {
    const w = await mountAt("/", { wide: false });
    expect(w.findAll("nav a").map((a) => a.text())).toEqual(["Chat", "Presupuestos", "Facturas"]);
    expect(await menuItems(w)).toEqual(["Documentos", "Compras", "Mis datos", "Demostración"]);
  });

  it("marca el enlace activo con aria-current, también en el detalle req('RNF-10')", async () => {
    const chat = await mountAt("/");
    const [c, d] = chat.findAll("nav a");
    expect(c!.attributes("aria-current")).toBe("page");
    expect(d!.attributes("aria-current")).toBeUndefined();

    for (const path of ["/documentos", "/documentos/abc"]) {
      const w = await mountAt(path);
      const [c2, d2] = w.findAll("nav a");
      expect(d2!.attributes("aria-current")).toBe("page");
      expect(c2!.attributes("aria-current")).toBeUndefined();
    }
  });

  it("Presupuestos está activo en el listado, en el detalle y en el catálogo req('RF-PR-01')", async () => {
    // R8-F-11: también al facturar uno.
    for (const path of [
      "/presupuestos",
      "/presupuestos/abc",
      "/catalogo",
      "/presupuestos/abc/facturar",
    ]) {
      const w = await mountAt(path);
      const links = w.findAll("nav a");
      expect(links[2]!.attributes("aria-current")).toBe("page");
      expect(links[0]!.attributes("aria-current")).toBeUndefined();
    }
  });

  it("Facturas está activo en el listado y en la ficha req('RF-FA-01')", async () => {
    // R8-F-11: también al corregir una.
    for (const path of ["/facturas", "/facturas/abc", "/facturas/abc/corregir"]) {
      const w = await mountAt(path);
      const links = w.findAll("nav a");
      expect(links[3]!.attributes("aria-current")).toBe("page");
      expect(links[2]!.attributes("aria-current")).toBeUndefined();
    }
  });

  it("Compras se abre desde «Más» en todas las anchuras req('RF-CM-01')", async () => {
    for (const wide of [true, false]) {
      const w = await mountAt("/compras", { wide });
      expect(more(w).attributes("aria-current")).toBe("page");
      expect(w.findAll("nav a[aria-current]")).toHaveLength(0);
    }
  });

  it("«Más» lleva aria-current en Mis datos, y en Documentos solo en el móvil req('RNF-10')", async () => {
    expect((await mountAt("/mis-datos")).get("nav button").attributes("aria-current")).toBe("page");
    const mobile = await mountAt("/documentos", { wide: false });
    expect(more(mobile).attributes("aria-current")).toBe("page");
    const wide = await mountAt("/documentos");
    expect(more(wide).attributes("aria-current")).toBeUndefined();
  });

  it("el enlace de salto sigue siendo el primero req('RNF-10')", async () => {
    const w = await mountAt("/");
    expect(w.findAll("a")[0]!.attributes("href")).toBe("#contenido");
  });
});

describe("Espacio de la sesión", () => {
  it("CA-FA-06: en la demostración se ve la banda y «Más» ofrece salir req('RF-CF-04')", async () => {
    const w = await mountAt("/", { space: "demo" });
    expect(w.find("[data-testid='demo-band']").exists()).toBe(true);
    expect(await menuItems(w)).toContain("Salir de la demostración");
    const own = await mountAt("/");
    expect(own.find("[data-testid='demo-band']").exists()).toBe(false);
  });

  it("CA-FA-08: un 409 espacio-cambiado enseña el aviso para recargar req('RF-CF-04') req('RN-10')", async () => {
    const w = await mountAt("/");
    expect(w.find("[data-testid='space-changed']").exists()).toBe(false);
    spaceChanged.value = true;
    await flushPromises();
    const alert = w.get("[data-testid='space-changed']");
    expect(alert.text()).toContain("Recargar");
  });
});
