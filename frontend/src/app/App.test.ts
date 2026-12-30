import { afterEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { createI18n } from "vue-i18n";
import { sessionRejections } from "@/api/session";
import { navigation, spaceChanged } from "@/api/space";
import { sessionEnded, takePlace } from "@/features/account/accessState";
import esES from "@/i18n/es-ES";
import { useSessionStore } from "@/stores/session";
import { useAiNoticeStore } from "@/stores/aiNotice";
import { PENDING_NOTICE, testUser } from "@/test/user";
import App from "./App.vue";

const stub = { template: "<div />" };
const auth = { requiresAuth: true };
/** Una pantalla con datos y con cambios sin guardar: no deja salir. */
const editor = {
  template: "<main>Marta López, 1.210,00 €</main>",
  beforeRouteLeave: () => false,
};

const MOBILE = 360;
const TABLET = 800;
const DESKTOP = 1280;

/** jsdom no trae matchMedia: aquí se decide la anchura de la pantalla. */
function screen(width: number) {
  vi.stubGlobal(
    "matchMedia",
    (query: string) =>
      ({
        matches: width >= Number(/min-width: (\d+)px/.exec(query)![1]),
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }) as unknown as MediaQueryList,
  );
}

async function mountAt(path: string, { width = TABLET, space = "own" as "own" | "demo" } = {}) {
  screen(width);
  setActivePinia(createPinia());
  const session = useSessionStore();
  session.user = testUser({ space });
  session.loaded = true;
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "chat", component: stub, meta: auth },
      { path: "/conversaciones", name: "conversations", component: stub, meta: auth },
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
      { path: "/ajustes", name: "settings", component: stub, meta: auth },
      { path: "/con-cambios", name: "editor", component: editor, meta: auth },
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
  sessionEnded.value = false;
  takePlace(undefined);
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

  const linkTexts = (w: Awaited<ReturnType<typeof mountAt>>) =>
    w.findAll("nav a").map((a) => a.text());

  it("K14: en el móvil, tres secciones a la vista y el resto en «Más» req('RNF-10')", async () => {
    const w = await mountAt("/", { width: MOBILE });
    expect(linkTexts(w)).toEqual(["Chat", "Presupuestos", "Facturas"]);
    expect(more(w).text()).toBe("Más");
    expect(await menuItems(w)).toEqual([
      "Documentos",
      "Compras",
      "Catálogo",
      "Mis datos",
      "Ajustes",
      "Probar con datos de ejemplo",
      "Cerrar sesión",
    ]);
  });

  it("K14: desde 640 px, Documentos pasa a la vista req('RNF-10') req('RF-FA-01')", async () => {
    for (const width of [640, 1023]) {
      const w = await mountAt("/", { width });
      const links = w.findAll("nav a");
      expect(linkTexts(w)).toEqual(["Chat", "Presupuestos", "Facturas", "Documentos"]);
      expect(links.map((a) => a.attributes("href"))).toEqual([
        "/",
        "/presupuestos",
        "/facturas",
        "/documentos",
      ]);
      for (const a of links) expect(a.classes()).toContain("min-h-11");
      expect(await menuItems(w)).toEqual([
        "Compras",
        "Catálogo",
        "Mis datos",
        "Ajustes",
        "Probar con datos de ejemplo",
        "Cerrar sesión",
      ]);
    }
  });

  it("K14: desde 1024 px, todo a la vista y un menú «Cuenta» req('RNF-10')", async () => {
    const w = await mountAt("/", { width: 1024 });
    expect(linkTexts(w)).toEqual([
      "Chat",
      "Presupuestos",
      "Facturas",
      "Documentos",
      "Compras",
      "Catálogo",
    ]);
    expect(more(w).text()).toBe("Cuenta");
    expect(more(w).attributes("aria-label")).toBe("Cuenta");
    expect(await menuItems(w)).toEqual([
      "Mis datos",
      "Ajustes",
      "Probar con datos de ejemplo",
      "Cerrar sesión",
    ]);
  });

  it("marca la sección actual con aria-current, también en sus detalles req('RNF-10') req('RF-PR-01') req('RF-FA-01')", async () => {
    // R8-F-11: también al facturar un presupuesto y al corregir una factura.
    const sections: Record<string, string[]> = {
      Chat: ["/"],
      Presupuestos: ["/presupuestos", "/presupuestos/abc", "/presupuestos/abc/facturar"],
      Facturas: ["/facturas", "/facturas/abc", "/facturas/abc/corregir"],
      Documentos: ["/documentos", "/documentos/abc"],
      Compras: ["/compras"],
      Catálogo: ["/catalogo"],
    };
    for (const [name, paths] of Object.entries(sections)) {
      for (const path of paths) {
        const w = await mountAt(path, { width: DESKTOP });
        expect(w.findAll("nav a[aria-current='page']").map((a) => a.text())).toEqual([name]);
        expect(more(w).attributes("aria-current")).toBeUndefined();
      }
    }
  });

  it("si la sección actual está en el menú, lo dice su botón req('RNF-10') req('RF-CM-01')", async () => {
    const hidden: Array<[string, number]> = [
      ["/documentos/abc", MOBILE],
      ["/compras", MOBILE],
      ["/compras", TABLET],
      ["/catalogo", TABLET],
      ["/mis-datos", DESKTOP],
      ["/ajustes", DESKTOP],
    ];
    for (const [path, width] of hidden) {
      const w = await mountAt(path, { width });
      expect(more(w).attributes("aria-current")).toBe("page");
      expect(w.findAll("nav a[aria-current]")).toHaveLength(0);
    }
  });

  it("«Ajustes» del menú lleva a su pantalla req('RNF-10')", async () => {
    const w = await mountAt("/");
    await more(w).trigger("click");
    await w
      .findAll("[role='menuitem']")
      .find((i) => i.text() === "Ajustes")!
      .trigger("click");
    await flushPromises();
    expect(more(w).attributes("aria-current")).toBe("page");
  });

  it("el enlace de salto sigue siendo el primero req('RNF-10')", async () => {
    const w = await mountAt("/");
    expect(w.findAll("a")[0]!.attributes("href")).toBe("#contenido");
  });
});

describe("Aviso de IA en la app (docs/11 §4.1)", () => {
  it("la hoja sale sobre cualquier pantalla cuando alguien va a usar la IA req('RNF-01')", async () => {
    const w = await mountAt("/documentos");
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    void useAiNoticeStore().ensure();
    await flushPromises();
    expect(w.get("[role='dialog']").text()).toContain("Claude, de Anthropic");
  });

  it("R10-14: al cambiar de pantalla se retira, y quien esperaba no usa la IA req('RNF-01')", async () => {
    const w = await mountAt("/");
    useSessionStore().user = testUser({ ai_notice: PENDING_NOTICE });
    const answered = vi.fn();
    void useAiNoticeStore().ensure().then(answered);
    await flushPromises();
    await w.vm.$router.push("/facturas");
    await flushPromises();
    expect(w.find("[role='dialog']").exists()).toBe(false);
    expect(answered).toHaveBeenCalledWith(false);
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

describe("Sesión perdida con una pantalla abierta (S7-06)", () => {
  it("quita los datos al momento y va al acceso, aunque hubiera cambios sin guardar req('RNF-08')", async () => {
    const w = await mountAt("/con-cambios?linea=2");
    expect(w.text()).toContain("Marta López");
    sessionRejections.value++;
    await nextTick();
    expect(w.text()).not.toContain("Marta López");
    expect(w.find("nav").exists()).toBe(false);
    await flushPromises();
    expect(w.vm.$route.name).toBe("login");
    expect(sessionEnded.value).toBe(true);
    expect(takePlace(testUser().user_id)).toBe("/con-cambios?linea=2");
  });

  it("la página no se recuerda para otra persona ni desde la demostración req('RNF-08') req('RN-10')", async () => {
    await mountAt("/facturas");
    sessionRejections.value++;
    await flushPromises();
    expect(takePlace("otra")).toBeNull();
    expect(takePlace(testUser().user_id)).toBeNull();

    await mountAt("/facturas", { space: "demo" });
    sessionRejections.value++;
    await flushPromises();
    expect(takePlace(testUser().user_id)).toBeNull();
  });

  it("si el acceso no se puede cargar, recarga la página en él req('RNF-08')", async () => {
    const reload = vi.spyOn(navigation, "reload").mockImplementation(() => undefined);
    const w = await mountAt("/facturas");
    vi.spyOn(w.vm.$router, "replace").mockRejectedValue(new Error("chunk"));
    sessionRejections.value++;
    await flushPromises();
    expect(reload).toHaveBeenCalledWith("/acceso");
    reload.mockRestore();
  });

  it("cerrar la sesión a propósito no dice que se haya perdido req('RF-AC-02')", async () => {
    await mountAt("/facturas");
    const session = useSessionStore();
    session.closing = true;
    session.clear();
    await flushPromises();
    expect(sessionEnded.value).toBe(false);
  });
});
