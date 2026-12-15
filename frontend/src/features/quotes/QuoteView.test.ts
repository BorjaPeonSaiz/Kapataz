// /presupuestos/:id y /presupuestos/:id/versiones/:n: qué pantalla sale según la respuesta.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({ getQuote: vi.fn(), getQuoteVersion: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import QuoteDetail from "./QuoteDetail.vue";
import QuoteEditor from "./QuoteEditor.vue";
import QuoteVersionView from "./QuoteVersionView.vue";
import QuoteView from "./QuoteView.vue";
import { quote, QUOTE_ID, sentQuote, testRouter, version } from "./testing";

const PATH = `/presupuestos/${QUOTE_ID}`;
let wrapper: VueWrapper | null = null;

async function open(path = PATH) {
  const router = testRouter([
    { path: "/presupuestos/:id", name: "quote", component: QuoteView },
    { path: "/presupuestos/:id/versiones/:n", name: "quote-version", component: QuoteVersionView },
  ]);
  await router.push(path);
  wrapper = mount(RouterView, {
    global: { plugins: [router], stubs: { QuoteDetail: true, QuoteEditor: true } },
  });
  await flushPromises();
  return { w: wrapper, router };
}
const retry = (w: VueWrapper) =>
  w.findAll("button").find((b) => b.text() === "Volver a intentarlo")!;

beforeEach(() => {
  setActivePinia(createPinia());
  api.getQuote.mockReset().mockResolvedValue({ ok: true, data: quote() });
  api.getQuoteVersion.mockReset();
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("QuoteView", () => {
  it("un borrador abre el editor y un enviado, la ficha req('RF-PR-04')", async () => {
    const draft = await open();
    expect(draft.w.findComponent(QuoteEditor).exists()).toBe(true);
    draft.w.unmount();

    api.getQuote.mockResolvedValue({ ok: true, data: sentQuote() });
    const { w } = await open();
    expect(w.findComponent(QuoteDetail).exists()).toBe(true);
    expect(w.findComponent(QuoteEditor).exists()).toBe(false);
  });

  it("en solo lectura un borrador abre la ficha, no el editor req('RN-12')", async () => {
    useQuotesStore().readOnly = true;
    const { w } = await open();
    expect(w.findComponent(QuoteEditor).exists()).toBe(false);
    expect(w.findComponent(QuoteDetail).exists()).toBe(true);
  });

  it("un 404 lo dice, lleva a la lista y no ofrece reintentar req('RN-10')", async () => {
    api.getQuote.mockResolvedValue({ ok: false, status: 404, type: PROBLEM.quoteNotFound });
    const { w } = await open();
    expect(w.get("[role=alert]").text()).toContain(
      "Este presupuesto no existe o ya no está disponible.",
    );
    const link = w.get("a");
    expect(link.text()).toBe("Ir a Presupuestos");
    expect(link.attributes("href")).toBe("/presupuestos");
    expect(retry(w)).toBeUndefined();
  });

  it.each([
    ["sin conexión", { ok: false, offline: true }, "No hay conexión"],
    ["un error", { ok: false, status: 500 }, "No se ha podido cargar el presupuesto"],
  ])("%s se puede reintentar req('RNF-08')", async (_name, failure, text) => {
    api.getQuote.mockResolvedValueOnce(failure);
    const { w } = await open();
    expect(w.text()).toContain(text);
    await retry(w).trigger("click");
    await flushPromises();
    expect(w.findComponent(QuoteEditor).exists()).toBe(true);
  });

  it.each([
    ["cargando", new Promise(() => undefined)],
    ["no encontrado", Promise.resolve({ ok: false, status: 404 })],
    ["sin conexión", Promise.resolve({ ok: false, offline: true })],
    ["error", Promise.resolve({ ok: false, status: 500 })],
  ])("%s también tiene un único h1 req('RNF-10')", async (_name, response) => {
    api.getQuote.mockReturnValue(response);
    const { w } = await open();
    expect(w.findAll("h1").map((h) => h.text())).toEqual(["Presupuesto"]);
  });
});

describe("QuoteVersionView", () => {
  it("una versión anterior se pide aparte y se ve en la ficha req('RF-PR-05')", async () => {
    const old = version({ version: 1, state: "superseded" });
    const current = version({ id: "v2", version: 2, state: "sent" });
    api.getQuote.mockResolvedValue({ ok: true, data: sentQuote({ current_version: current }) });
    api.getQuoteVersion.mockResolvedValue({ ok: true, data: old });
    const { w } = await open(`${PATH}/versiones/1`);
    expect(api.getQuoteVersion).toHaveBeenCalledWith(QUOTE_ID, 1);
    expect(w.findComponent(QuoteDetail).props("version")).toEqual(old);
  });

  it("si esa versión es el borrador, lleva al editor req('RF-PR-05')", async () => {
    const { w, router } = await open(`${PATH}/versiones/1`);
    await flushPromises();
    expect(router.currentRoute.value.fullPath).toBe(PATH);
    expect(w.findComponent(QuoteEditor).exists()).toBe(true);
  });

  it("una versión que no existe es un 404 req('RF-PR-05')", async () => {
    api.getQuoteVersion.mockResolvedValue({ ok: false, status: 404 });
    const { w } = await open(`${PATH}/versiones/9`);
    expect(w.get("[role=alert]").text()).toContain("Este presupuesto no existe");
  });
});
