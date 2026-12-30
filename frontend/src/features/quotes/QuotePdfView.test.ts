import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({
  getQuote: vi.fn(),
  getQuoteVersion: vi.fn(),
  getQuotePdf: vi.fn(),
  getSendSummary: vi.fn(),
  quoteAction: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
vi.mock("@/features/documents/PdfViewer.vue", () => ({
  default: {
    props: ["file", "page", "label", "downloadName"],
    template: '<div data-testid="viewer" :aria-label="label">{{ downloadName }}</div>',
  },
}));

const suggestInstall = vi.hoisted(() => vi.fn());
vi.mock("@/features/pwa/install", () => ({ suggestInstall }));

import { online } from "@/lib/online";
import type { Quote, QuoteSendSummary } from "./api";
import QuotePdfView from "./QuotePdfView.vue";
import { LINE_ID, quote, QUOTE_ID, sentQuote, testRouter, version } from "./testing";
import { stubPdfDevice } from "./testingPdf";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");
const draft = () => quote({ lock_version: 4, current_version: version({ missing_send_data: [] }) });
const summary = (over: Partial<QuoteSendSummary> = {}): QuoteSendSummary => ({
  number: "P-2026-0015",
  version: 1,
  lock_version: 4,
  customer_name: "Ana Gil",
  base: "135.00",
  total: "148.50",
  vat_status: "resolved",
  valid_until: "2027-01-14",
  demo: false,
  missing: [],
  ...over,
});

async function open(q: Quote, query = "") {
  api.getQuote.mockResolvedValue({ ok: true, data: q });
  const router = testRouter([
    { path: "/presupuestos/:id/pdf", name: "quote-pdf", component: QuotePdfView },
  ]);
  await router.push(`/presupuestos/${QUOTE_ID}/pdf${query}`);
  await router.isReady();
  wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return { w: wrapper, router };
}
const button = (w: VueWrapper, text: string) =>
  w
    .get("[data-testid=pdf-actions]")
    .findAll("button")
    .find((b) => b.text() === text);
async function press(w: VueWrapper, text: string) {
  const b = button(w, text)!;
  (b.element as HTMLElement).focus();
  await b.trigger("click");
  await flushPromises();
}
async function confirm(w: VueWrapper) {
  await w.get("[role=dialog]").findAll("button").at(-1)!.trigger("click");
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  for (const mock of Object.values(api)) mock.mockReset();
  api.getQuotePdf.mockResolvedValue({ ok: true, data: new Blob(["%PDF"]) });
  api.getSendSummary.mockResolvedValue({ ok: true, data: summary() });
  api.quoteAction.mockResolvedValue({ ok: true, data: sentQuote({ lock_version: 5 }) });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.restoreAllMocks();
});

describe("QuotePdfView", () => {
  it("enseña el borrador con su aviso, la nota del visor y la vuelta req('RF-PR-06')", async () => {
    stubPdfDevice({ share: true });
    const { w } = await open(draft());
    expect(api.getQuotePdf).toHaveBeenCalledExactlyOnceWith(QUOTE_ID, 1);
    expect(w.get("[data-testid=viewer]").attributes("aria-label")).toBe("Vista previa del PDF");
    expect(w.text()).toContain("La marca «Borrador» desaparece cuando lo envías");
    expect(w.text()).toContain("Esta vista previa es una imagen del PDF");
    expect(w.get("header a").attributes("href")).toBe(`/presupuestos/${QUOTE_ID}`);
  });

  it("hay un solo botón principal: compartir si se puede, si no descargar req('RF-PR-08')", async () => {
    stubPdfDevice({ share: true });
    const first = await open(draft());
    expect(button(first.w, "Compartir PDF")!.classes()).toContain("bg-primary");
    expect(button(first.w, "Descargar PDF")!.classes()).not.toContain("bg-primary");
    first.w.unmount();
    stubPdfDevice({ share: false });
    const { w } = await open(draft());
    expect(button(w, "Compartir PDF")).toBeUndefined();
    expect(button(w, "Descargar PDF")!.classes()).toContain("bg-primary");
  });

  it("un borrador pide confirmar, y «Volver» no cambia nada req('RF-PR-08')", async () => {
    const device = stubPdfDevice({ share: true });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    const dialog = w.get("[role=dialog]");
    const text = money(dialog.text());
    expect(text).toContain("Pasar a «Enviado»");
    expect(text).toContain("Ya no se podrá editar");
    expect(text).toContain("sin la marca «Borrador»");
    expect(text).toContain("lo compartes tú");
    expect(text).toContain("Ana Gil");
    expect(text).toContain("148,50 €");
    expect(text).toContain("14/01/2027");
    expect(text).not.toContain("demostración");
    // Un cliente largo sin espacios no puede sacar el total de la hoja (comprobado a 320 px).
    expect(dialog.get("[data-testid=send-summary]").classes()).toContain(
      "grid-cols-[auto_minmax(0,1fr)]",
    );
    expect(dialog.findAll("button").at(-1)!.text()).toBe("Compartir PDF");
    expect(document.activeElement?.textContent?.trim()).toBe("Volver");

    await dialog.trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(document.activeElement).toBe(button(w, "Compartir PDF")!.element);
    expect(api.quoteAction).not.toHaveBeenCalled();
    expect(device.shared).toEqual([]);
  });

  it("sin «Mis datos» no se envía: el panel lleva a rellenarlos y a volver aquí req('RF-PR-08') req('RF-CF-01')", async () => {
    stubPdfDevice({ share: true });
    api.getSendSummary.mockResolvedValue({
      ok: true,
      data: summary({ missing: [{ field: "issuer", line_id: null }] }),
    });
    const { w, router } = await open(draft());
    await press(w, "Compartir PDF");
    expect(w.find("[role=dialog]").exists()).toBe(false);
    const panel = w.get("[data-testid=missing-panel]");
    expect(panel.text()).toContain("Tus datos, en «Mis datos»");
    await panel.get("button").trigger("click");
    await flushPromises();
    const { name, query } = router.currentRoute.value;
    expect({ name, query }).toEqual({
      name: "profile",
      query: { campo: "name", volver: `/presupuestos/${QUOTE_ID}/pdf` },
    });
    expect(api.quoteAction).not.toHaveBeenCalled();
  });

  it("sin IVA resuelto dice «Total sin IVA», y en la demo avisa de la marca req('RF-PR-08')", async () => {
    stubPdfDevice({ share: false });
    api.getSendSummary.mockResolvedValue({
      ok: true,
      data: summary({ vat_status: "pending", total: null, demo: true }),
    });
    const { w } = await open(draft());
    await press(w, "Descargar PDF");
    const text = money(w.get("[role=dialog]").text());
    expect(text).toContain("Al descargar este PDF");
    expect(text).toMatch(/Total sin IVA\s*135,00 €/);
    expect(text).toContain("Documento de demostración");
  });

  it("al confirmar pasa a «Enviado» antes de compartir, y la marca se va req('RF-PR-08')", async () => {
    const order: string[] = [];
    const device = stubPdfDevice({ share: true, onDeliver: () => order.push("share") });
    api.quoteAction.mockImplementation(async () => {
      order.push("send");
      return { ok: true, data: sentQuote({ lock_version: 5 }) };
    });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    api.getQuotePdf.mockImplementation(async () => {
      order.push("pdf");
      return { ok: true, data: new Blob(["%PDF final"]) };
    });
    await confirm(w);
    expect(order).toEqual(["send", "pdf", "share"]);
    expect(api.quoteAction).toHaveBeenCalledExactlyOnceWith(QUOTE_ID, "send", 4);
    expect(device.shared).toEqual(["P-2026-0015.pdf"]);
    expect(w.get("[data-testid=live]").text()).toBe("Presupuesto marcado como enviado.");
    expect(w.text()).not.toContain("desaparece cuando lo envías");
    expect(w.find("[role=dialog]").exists()).toBe(false);
  });

  it("sin conexión no se envía; enviado, ofrece instalar la app req('RF-MO-03') req('RF-MO-01')", async () => {
    stubPdfDevice({ share: true });
    suggestInstall.mockClear();
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    online.value = false;
    await flushPromises();
    await confirm(w);
    online.value = true;
    await flushPromises();
    expect(api.quoteAction).not.toHaveBeenCalled();
    expect(suggestInstall).not.toHaveBeenCalled();
    await confirm(w);
    expect(api.quoteAction).toHaveBeenCalledTimes(1);
    expect(suggestInstall).toHaveBeenCalledTimes(1);
  });

  it("cerrar el menú de compartir no es un error, y se puede repetir req('RF-PR-08')", async () => {
    const device = stubPdfDevice({ share: true, failWith: "AbortError" });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    await confirm(w);
    expect(w.text()).toContain("ya está en «Enviado», pero no has compartido el PDF");
    expect(w.find("[role=alert]").exists()).toBe(false);
    device.options.failWith = undefined;
    await press(w, "Compartir PDF");
    expect(device.shared).toEqual(["P-2026-0015.pdf"]);
    expect(api.quoteAction).toHaveBeenCalledTimes(1);
    expect(w.text()).not.toContain("no has compartido el PDF");
  });

  it("si el gesto ha caducado, pide otro toque req('RF-PR-08')", async () => {
    stubPdfDevice({ share: true, failWith: "NotAllowedError" });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    await confirm(w);
    expect(w.text()).toContain("Listo: el presupuesto está en «Enviado»");
    expect(w.find("[role=alert]").exists()).toBe(false);
  });

  it("si el envío falla, sigue en borrador y el foco vuelve al botón req('RF-PR-08')", async () => {
    const device = stubPdfDevice({ share: true });
    api.quoteAction.mockResolvedValue({ ok: false, status: 500 });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    await confirm(w);
    expect(w.text()).toContain("No se ha podido marcar como enviado. No se ha cambiado nada.");
    expect(w.text()).toContain("desaparece cuando lo envías");
    expect(document.activeElement).toBe(button(w, "Compartir PDF")!.element);
    expect(device.shared).toEqual([]);
  });

  it("si faltan datos no abre la hoja y cada uno lleva a su campo req('RF-PR-08')", async () => {
    stubPdfDevice({ share: true });
    api.getSendSummary.mockResolvedValue({
      ok: true,
      data: summary({
        missing: [
          { field: "recipient_type", line_id: null },
          { field: "line_price", line_id: LINE_ID },
        ],
      }),
    });
    const { w, router } = await open(draft());
    await press(w, "Compartir PDF");
    expect(w.find("[role=dialog]").exists()).toBe(false);
    const panel = w.get("[data-testid=missing-panel]");
    expect(panel.text()).toContain("El precio de «Punto de luz»");
    await panel.findAll("button")[1]!.trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.fullPath).toBe(
      `/presupuestos/${QUOTE_ID}?faltan=1&linea=${LINE_ID}`,
    );
  });

  it("un 422 con la lista al enviar enseña el mismo panel req('RF-PR-08')", async () => {
    stubPdfDevice({ share: true });
    api.quoteAction.mockResolvedValue({
      ok: false,
      status: 422,
      missing: [{ field: "dwelling_over_two_years", line_id: null }],
    });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    await confirm(w);
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(w.find("[data-testid=missing-panel]").exists()).toBe(true);
  });

  it("si ha cambiado en otro dispositivo no se envía lo que no se ha visto req('RF-PR-08')", async () => {
    const device = stubPdfDevice({ share: true });
    api.getSendSummary.mockResolvedValue({ ok: true, data: summary({ lock_version: 9 }) });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(w.find("[role=alert]").exists()).toBe(true);
    expect(api.quoteAction).not.toHaveBeenCalled();
    expect(device.shared).toEqual([]);
  });

  it("un 409 al enviar avisa del cambio req('RF-PR-08')", async () => {
    stubPdfDevice({ share: true });
    api.quoteAction.mockResolvedValue({ ok: false, status: 409 });
    const { w } = await open(draft());
    await press(w, "Compartir PDF");
    await confirm(w);
    await w.get("[role=alert] button").trigger("click");
    await flushPromises();
    expect(api.getQuote).toHaveBeenCalledTimes(2);
  });

  it("un enviado se comparte y se descarga sin hoja ni cambios req('RF-PR-08')", async () => {
    const device = stubPdfDevice({ share: true });
    const { w } = await open(sentQuote());
    await press(w, "Compartir PDF");
    await press(w, "Descargar PDF");
    expect(device.shared).toEqual(["P-2026-0015.pdf"]);
    expect(device.downloads).toEqual(["P-2026-0015.pdf"]);
    expect(api.getSendSummary).not.toHaveBeenCalled();
    expect(api.quoteAction).not.toHaveBeenCalled();
  });

  it("con ?version pide esa versión, con su nombre y su vuelta req('RF-PR-06')", async () => {
    const device = stubPdfDevice({ share: false });
    const old = version({ version: 2, state: "superseded", missing_send_data: [] });
    const current = version({ version: 3, state: "sent", missing_send_data: [] });
    api.getQuoteVersion.mockResolvedValue({ ok: true, data: old });
    const { w } = await open(
      sentQuote({ current_version: current, in_force_version: 3 }),
      "?version=2",
    );
    expect(api.getQuotePdf).toHaveBeenCalledExactlyOnceWith(QUOTE_ID, 2);
    expect(w.get("header a").attributes("href")).toBe(`/presupuestos/${QUOTE_ID}/versiones/2`);
    await press(w, "Descargar PDF");
    expect(device.downloads).toEqual(["P-2026-0015-v2.pdf"]);
  });

  it("sin suscripción el borrador se descarga con su marca, sin enviarse req('RN-12')", async () => {
    const device = stubPdfDevice({ share: false });
    useQuotesStore().readOnly = true;
    const { w } = await open(draft());
    await press(w, "Descargar PDF");
    expect(device.downloads).toEqual(["P-2026-0015.pdf"]);
    expect(api.quoteAction).not.toHaveBeenCalled();
  });

  it("si la suscripción termina al enviar, se dice el motivo req('RN-12')", async () => {
    stubPdfDevice({ share: false });
    api.quoteAction.mockResolvedValue({
      ok: false,
      status: 403,
      type: PROBLEM.subscriptionInactive,
    });
    const { w } = await open(draft());
    await press(w, "Descargar PDF");
    await confirm(w);
    expect(w.text()).not.toContain("Inténtalo de nuevo");
    expect(w.get("[role=alert]").text()).not.toBe("");
    expect(useQuotesStore().readOnly).toBe(true);
  });

  it("si el PDF no se puede preparar, ofrece reintentar y no deja compartir req('RF-PR-06')", async () => {
    const device = stubPdfDevice({ share: true });
    api.getQuotePdf.mockResolvedValueOnce({ ok: false, status: 500 });
    const { w } = await open(sentQuote());
    expect(w.get("[role=alert]").text()).toContain("No se ha podido preparar el PDF");
    await press(w, "Compartir PDF");
    expect(device.shared).toEqual([]);
    await w.get("[role=alert] button").trigger("click");
    await flushPromises();
    expect(w.find("[data-testid=viewer]").exists()).toBe(true);
  });
});
