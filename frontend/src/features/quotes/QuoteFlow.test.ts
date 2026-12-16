// Recorridos con `QuoteView` de verdad, sin sustituir el editor ni la ficha, contra un servidor
// simulado con las reglas del real: rechaza líneas que no conoce y un `lock_version` antiguo. Los
// fallos de la revisión de cierre del Bloque 7 (R7) solo se veían con las piezas juntas.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({
  getQuote: vi.fn(),
  getQuoteVersion: vi.fn(),
  saveQuoteDraft: vi.fn(),
  quoteAction: vi.fn(),
  duplicateQuote: vi.fn(),
  getPriceProposal: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const catalogApi = vi.hoisted(() => ({ listCatalogItems: vi.fn(), updateCatalogItem: vi.fn() }));
vi.mock("@/features/catalog/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/catalog/api")>()),
  ...catalogApi,
}));
const customersApi = vi.hoisted(() => ({ searchCustomers: vi.fn() }));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  ...customersApi,
}));

import type { Quote, QuoteDraftBody, QuoteVersion } from "./api";
import QuoteVersionView from "./QuoteVersionView.vue";
import QuoteView from "./QuoteView.vue";
import {
  catalogItem,
  line,
  quote,
  QUOTE_ID,
  sentQuote,
  source,
  testRouter,
  version,
} from "./testing";
import { AUTOSAVE_MS, RETRY_MS, UNDO_MS } from "./useQuoteDraft";

const PATH = `/presupuestos/${QUOTE_ID}`;
const OTHER_ID = "q2222222-2222-4222-8222-222222222222";
const ok = (data: Quote): ApiResult<Quote> => ({ ok: true, data });
const modified = { ok: false, status: 409, type: PROBLEM.quoteModified };

let stored: Quote;
let created = 0;
let wrapper: VueWrapper | null = null;

function save(body: QuoteDraftBody): ApiResult<Quote> {
  if (body.lock_version !== stored.lock_version) return modified as ApiResult<Quote>;
  const known = new Map(stored.current_version.lines.map((l) => [l.id, l]));
  const lines = [];
  for (const l of body.lines ?? []) {
    const before = l.id ? known.get(l.id) : undefined;
    if (l.id && !before) {
      return { ok: false, status: 422, type: "/problemas/linea-no-encontrada" } as ApiResult<Quote>;
    }
    lines.push(
      line({
        ...before,
        id: before?.id ?? `nueva-${++created}`,
        description: l.description,
        quantity: l.quantity,
        unit: l.unit ?? null,
        unit_price: l.unit_price ?? null,
        amount: l.unit_price ? "999.00" : null,
        price_source: l.catalog_item_id
          ? source({ kind: "catalog", reference_id: l.catalog_item_id })
          : (before?.price_source ?? source({ kind: "manual" })),
      }),
    );
  }
  stored = {
    ...stored,
    lock_version: stored.lock_version + 1,
    current_version: { ...stored.current_version, subject: body.subject ?? null, lines },
  };
  return ok(stored);
}

const settle = () => vi.advanceTimersByTimeAsync(0);

async function open(path = PATH) {
  const router = testRouter([
    { path: "/presupuestos/:id", name: "quote", component: QuoteView },
    { path: "/presupuestos/:id/versiones/:n", name: "quote-version", component: QuoteVersionView },
  ]);
  await router.push(path);
  wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await settle();
  return { w: wrapper, router };
}
const button = (w: VueWrapper, text: string) => w.findAll("button").find((b) => b.text() === text);
const press = async (w: VueWrapper, text: string) => {
  await button(w, text)!.trigger("click");
  await settle();
};
const inSheet = async (w: VueWrapper, text: string) => {
  const found = w.get("[role=dialog]").findAll("button");
  await found.find((b) => b.text() === text)!.trigger("click");
  await settle();
};
const menu = async (w: VueWrapper, text: string) => {
  await w.get("button[aria-haspopup=menu]").trigger("click");
  await w
    .findAll("[role=menuitem]")
    .find((i) => i.text() === text)!
    .trigger("click");
  await settle();
};
const subject = (w: VueWrapper) => w.get("[data-field=subject] input");
const status = (w: VueWrapper) => w.get("[data-testid=save-status]").text();
const headings = (w: VueWrapper) => w.findAll("[data-testid=quote-line] h3").map((h) => h.text());

/** Un enviado con una versión 2 en borrador, como lo devuelve el servidor. */
function revised(): Quote {
  const draft = version({ id: "v2", version: 2 });
  return sentQuote({
    status: "draft",
    has_unsent_version: true,
    lock_version: 4,
    current_version: draft,
    versions: [1, 2].map((n) => ({
      version: n,
      state: n === 1 ? ("sent" as const) : ("draft" as const),
      created_at: draft.created_at,
      sent_at: n === 1 ? "2026-12-02T09:00:00Z" : null,
      valid_until: null,
      base: "135.00",
      total: n === 1 ? "148.50" : null,
    })),
  });
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.useFakeTimers();
  vi.clearAllMocks();
  stored = quote();
  api.getQuote.mockImplementation(async () => ok(stored));
  api.saveQuoteDraft.mockImplementation(async (_id: string, body: QuoteDraftBody) => save(body));
  api.getPriceProposal.mockResolvedValue({ ok: true, data: { usual: null } });
  catalogApi.listCatalogItems.mockResolvedValue({ ok: true, data: { items: [catalogItem()] } });
  customersApi.searchCustomers.mockResolvedValue({ ok: true, data: { items: [] } });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("versión nueva sobre un enviado", () => {
  it("descartarla abre la ficha de la versión enviada y lo dice req('RF-PR-04')", async () => {
    stored = revised();
    api.quoteAction.mockImplementation(async () => {
      stored = sentQuote({ lock_version: 5 });
      return ok(stored);
    });
    const { w } = await open();

    await menu(w, "Descartar la versión nueva");
    await inSheet(w, "Descartar la versión nueva");

    expect(w.find("[data-testid=save-status]").exists()).toBe(false);
    expect(w.text()).toContain("Versión nueva descartada.");
    expect(button(w, "Marcar aceptado")).toBeTruthy();
  });

  it("descartarla espera al guardado en curso y usa su versión de bloqueo req('RF-PR-04')", async () => {
    stored = revised();
    let release!: () => void;
    api.saveQuoteDraft.mockImplementationOnce(
      (_id: string, body: QuoteDraftBody) =>
        new Promise((resolve) => (release = () => resolve(save(body)))),
    );
    api.quoteAction.mockResolvedValue(modified);
    const { w } = await open();
    await subject(w).setValue("a medias");
    await subject(w).trigger("focusout");
    await settle();

    await menu(w, "Descartar la versión nueva");
    await inSheet(w, "Descartar la versión nueva");
    expect(api.quoteAction).not.toHaveBeenCalled();
    release();
    await settle();

    expect(api.quoteAction).toHaveBeenCalledWith(QUOTE_ID, "discard-version", 5);
  });

  it("la versión enviada se ve «Enviado», con el motivo del bloqueo req('RF-PR-04')", async () => {
    stored = revised();
    api.getQuoteVersion.mockResolvedValue({ ok: true, data: sentQuote().current_version });

    const { w } = await open(`${PATH}/versiones/1`);

    expect(w.get("header").text()).toContain("Enviado");
    expect(w.text()).toContain("Tienes una versión nueva sin enviar");
    expect(w.text()).toContain("Seguir con la versión 2");
    const first = w.findAll("[data-testid=versions] li").at(-1)!.text();
    expect(first).toContain("Enviado");
    expect(first).toContain("Vigente");
  });

  it("el historial no da la base por el total req('RN-02')", async () => {
    stored = revised();
    const { w } = await open();
    const newest = w.get("[data-testid=versions] li").text().replace(/\s/g, " ");
    expect(newest).toContain("135,00 € sin IVA");
  });
});

describe("quitar una línea y deshacer", () => {
  const withSources = () =>
    quote({
      current_version: version({
        lines: [
          line({
            id: "a",
            description: "A",
            price_source: source({ kind: "catalog", reference_id: "k9" }),
          }),
          line({ id: "b", description: "B" }),
        ],
      }),
    });
  async function removeFirst(w: VueWrapper) {
    await w.get("[data-testid=quote-line] button").trigger("click");
    await press(w, "Quitar");
  }

  it("a tiempo, la línea vuelve tal cual, con su id req('RF-PR-01')", async () => {
    stored = withSources();
    const { w } = await open();

    await removeFirst(w);
    await vi.advanceTimersByTimeAsync(UNDO_MS - 1);
    expect(api.saveQuoteDraft).not.toHaveBeenCalled();
    await press(w, "Deshacer");

    expect(stored.current_version.lines.map((l) => l.id)).toEqual(["a", "b"]);
    expect(status(w)).toBe("Guardado");
  });

  it("ya guardada sin ella, vuelve como nueva, cita el catálogo y se sigue guardando req('RN-06')", async () => {
    stored = withSources();
    const { w } = await open();

    await removeFirst(w);
    await vi.advanceTimersByTimeAsync(UNDO_MS);
    expect(stored.current_version.lines.map((l) => l.id)).toEqual(["b"]);
    await press(w, "Deshacer");

    expect(status(w)).toBe("Guardado");
    expect(headings(w)).toEqual(["A", "B"]);
    expect(stored.current_version.lines[0]!.price_source).toMatchObject({
      kind: "catalog",
      reference_id: "k9",
    });
    await subject(w).setValue("después");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(stored.current_version.subject).toBe("después");
  });
});

describe("no perder lo escrito", () => {
  const offline = { ok: false, status: 0, offline: true };

  it("pasar a otro presupuesto con cambios sin guardar pregunta antes req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue(offline);
    const { w, router } = await open();
    await subject(w).setValue("sin guardar");

    void router.push(`/presupuestos/${OTHER_ID}`);
    await settle();
    expect(w.get("[role=dialog]").text()).toContain("Hay cambios sin guardar");
    await inSheet(w, "Seguir aquí");

    expect(router.currentRoute.value.params.id).toBe(QUOTE_ID);
    expect((subject(w).element as HTMLInputElement).value).toBe("sin guardar");
  });

  it("cerrar la pestaña avisa solo si queda algo sin guardar req('RF-PR-02')", async () => {
    const { w } = await open();
    const leave = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(leave()).toBe(false);
    await subject(w).setValue("a medias");
    expect(leave()).toBe(true);
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(leave()).toBe(false);
  });

  it("tras un corte puntual se guarda solo, sin el evento `online` req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValueOnce(offline);
    const { w } = await open();
    await subject(w).setValue("corte");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(status(w)).toContain("no hay conexión");
    expect(w.get("[data-testid=live]").text()).toContain("no hay conexión");

    await vi.advanceTimersByTimeAsync(RETRY_MS[0]);

    expect(status(w)).toBe("Guardado");
    expect(stored.current_version.subject).toBe("corte");
  });

  it("duplicar guarda antes; si no puede, no duplica y lo dice req('RF-PR-01')", async () => {
    const { w } = await open();
    await subject(w).setValue("lo último");
    await menu(w, "Duplicar");
    expect(stored.current_version.subject).toBe("lo último");
    await inSheet(w, "Volver");

    api.saveQuoteDraft.mockResolvedValue(offline);
    await subject(w).setValue("sin red");
    await menu(w, "Duplicar");

    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(w.text()).toContain("Para duplicarlo, antes tiene que guardarse");
  });

  it("la copia exige un cliente elegido, no un nombre escrito encima req('RF-PR-01')", async () => {
    const { w } = await open();
    await menu(w, "Duplicar");
    await w.get("[role=dialog] input").setValue("Pedro Ruiz");
    await inSheet(w, "Crear copia");

    expect(api.duplicateQuote).not.toHaveBeenCalled();
    expect(w.get("[role=dialog]").text()).toContain("Elige un cliente de la lista.");
  });

  it("enviado en otro sitio: no se edita, y lo escrito llega a la versión nueva req('RF-PR-04')", async () => {
    const { w } = await open();
    stored = sentQuote({ lock_version: 9 });
    await subject(w).setValue("lo mío");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    await press(w, "Cargar lo último");

    expect(w.text()).toContain("Este presupuesto ya está enviado");
    expect(subject(w).attributes("readonly")).toBeDefined();
    expect(w.get("header").text()).toContain("Enviado");

    api.quoteAction.mockImplementation(async () => {
      stored = revised();
      return ok(stored);
    });
    await press(w, "Crear versión nueva");

    expect(api.quoteAction).toHaveBeenCalledWith(QUOTE_ID, "revise", 9);
    expect(w.text()).toContain("Versión 2, en borrador");
    expect(w.text()).toContain("Lo que habías escrito");
    expect(w.text()).toContain("lo mío");
  });

  it("si la suscripción termina, la ficha enseña lo último guardado req('RN-12')", async () => {
    const { w } = await open();
    await subject(w).setValue("guardado después");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);

    useQuotesStore().readOnly = true;
    await settle();

    expect(w.find("[data-testid=save-status]").exists()).toBe(false);
    expect(w.text()).toContain("guardado después");
  });
});

describe("elegir del catálogo mientras se guarda", () => {
  it("no pierde la cita del catálogo req('RN-06')", async () => {
    let release!: () => void;
    api.saveQuoteDraft.mockImplementationOnce(
      (_id: string, body: QuoteDraftBody) =>
        new Promise((resolve) => (release = () => resolve(save(body)))),
    );
    const { w } = await open();
    await w.get("[data-testid=quote-line] button").trigger("click");
    const concept = w.get("[data-field=description] input");
    await concept.setValue("Punto");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);

    await w.get("[role=option]").trigger("mousedown");
    await w.get("[role=option]").trigger("click");
    await settle();
    release();
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);

    expect(stored.current_version.lines[0]!.price_source).toMatchObject({
      kind: "catalog",
      reference_id: catalogItem().id,
    });
  });
});

describe("aceptar y rechazar", () => {
  const accepted = (): Quote => sentQuote({ status: "accepted", lock_version: 2 });

  it.each([PATH, `${PATH}/versiones/1`])(
    "en %s lo anuncia y lleva el foco al título req('RF-PR-04')",
    async (path) => {
      stored = sentQuote();
      api.quoteAction.mockImplementation(async () => ok((stored = accepted())));
      const { w } = await open(path);

      await press(w, "Marcar aceptado");
      await inSheet(w, "Marcar aceptado");

      expect(w.get("header [role=status]").text()).toBe(
        "Presupuesto P-2026-0015 marcado como aceptado.",
      );
      expect(document.activeElement).toBe(w.get("h1").element);
      expect(w.get("header").text()).toContain("Aceptado");
    },
  );

  it("un 409 vuelve a leer sin borrar el motivo req('RF-PR-04')", async () => {
    stored = sentQuote();
    api.quoteAction.mockResolvedValue(modified);
    const { w } = await open();
    stored = sentQuote({ status: "expired", lock_version: 2 });

    await press(w, "Marcar aceptado");
    await inSheet(w, "Marcar aceptado");

    expect(w.get("header").text()).toContain("Caducado");
    expect(w.get("[role=alert]").text()).not.toBe("");
  });
});

describe("«Completar» un dato que falta", () => {
  it("marca el campo afectado y lo explica, no solo lo enfoca req('RNF-10')", async () => {
    const unpriced: QuoteVersion = version({
      lines: [line({ unit_price: null, amount: null, price_source: source() })],
      missing_send_data: [
        { field: "recipient_type", line_id: null },
        { field: "line_price", line_id: line().id },
      ],
    });
    stored = quote({ current_version: unpriced });

    const { w } = await open(`${PATH}?faltan`);
    await w.get("[data-testid=quote-line] button").trigger("click");

    const recipient = w.get("[data-field=recipient_type]");
    expect(recipient.attributes("aria-invalid")).toBe("true");
    expect(w.get(`#${recipient.attributes("aria-describedby")}`).text()).toContain(
      "Elige una opción",
    );
    expect(w.get("[data-field=unitPrice] input").attributes("aria-invalid")).toBe("true");
  });
});
