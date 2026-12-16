import { describe, expect, it } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { createI18n } from "vue-i18n";
import esES from "@/i18n/es-ES";
import App from "./App.vue";

const stub = { template: "<div />" };

async function mountAt(path: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "chat", component: stub, meta: { requiresAuth: true } },
      { path: "/documentos", name: "documents", component: stub, meta: { requiresAuth: true } },
      {
        path: "/documentos/:id",
        name: "document-review",
        component: stub,
        meta: { requiresAuth: true },
      },
      { path: "/presupuestos", name: "quotes", component: stub, meta: { requiresAuth: true } },
      { path: "/presupuestos/:id", name: "quote", component: stub, meta: { requiresAuth: true } },
      { path: "/catalogo", name: "catalog", component: stub, meta: { requiresAuth: true } },
      { path: "/acceso", name: "login", component: stub },
    ],
  });
  await router.push(path);
  const i18n = createI18n({ legacy: false, locale: "es-ES", messages: { "es-ES": esES } });
  const w = mount(App, { global: { plugins: [router, i18n] } });
  await flushPromises();
  return w;
}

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

  it("sus tres enlaces van al chat, a Documentos y a Presupuestos req('RNF-10')", async () => {
    const w = await mountAt("/");
    const links = w.findAll("nav a");
    expect(links.map((a) => a.text())).toEqual(["Chat", "Documentos", "Presupuestos"]);
    expect(links.map((a) => a.attributes("href"))).toEqual(["/", "/documentos", "/presupuestos"]);
    for (const a of links) expect(a.classes()).toContain("min-h-11");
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
    for (const path of ["/presupuestos", "/presupuestos/abc", "/catalogo"]) {
      const w = await mountAt(path);
      const links = w.findAll("nav a");
      expect(links[2]!.attributes("aria-current")).toBe("page");
      expect(links[0]!.attributes("aria-current")).toBeUndefined();
    }
  });

  it("el enlace de salto sigue siendo el primero req('RNF-10')", async () => {
    const w = await mountAt("/");
    expect(w.findAll("a")[0]!.attributes("href")).toBe("#contenido");
  });
});
