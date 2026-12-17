import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({
  quoteAction: vi.fn(),
  duplicateQuote: vi.fn(),
  getQuotePdf: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  searchCustomers: vi.fn().mockResolvedValue({ ok: true, data: [] }),
}));

import type { Quote } from "./api";
import QuoteDetail from "./QuoteDetail.vue";
import { quote, QUOTE_ID, sentQuote, testRouter, version } from "./testing";
import { stubPdfDevice } from "./testingPdf";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

async function mountDetail(q: Quote = sentQuote(), v = q.current_version) {
  const router = testRouter();
  await router.push("/presupuestos/x");
  await router.isReady();
  wrapper = mount(QuoteDetail, {
    props: { quote: q, version: v },
    global: { plugins: [router] },
    attachTo: document.body,
  });
  await flushPromises();
  return { w: wrapper, router };
}
const button = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text().includes(text));
const actions = (w: VueWrapper) => w.get("[data-testid=actions]");

beforeEach(() => {
  setActivePinia(createPinia());
  api.quoteAction.mockReset();
  api.duplicateQuote.mockReset();
  api.getQuotePdf.mockReset().mockResolvedValue({ ok: true, data: new Blob(["%PDF"]) });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.restoreAllMocks();
});

describe("QuoteDetail", () => {
  it("un enviado ofrece aceptar, rechazar y modificar, y el total viene de la API req('RF-PR-04')", async () => {
    const { w } = await mountDetail();
    expect(w.get("h1").text()).toContain("P-2026-0015");
    expect(button(w, "Marcar aceptado")).toBeTruthy();
    expect(button(w, "Marcar rechazado")).toBeTruthy();
    expect(button(w, "Modificar")).toBeTruthy();
    expect(money(w.text())).toContain("148,50 €");
  });

  it("aceptar pide confirmación y envía la versión de bloqueo req('RF-PR-04')", async () => {
    api.quoteAction.mockResolvedValue({ ok: true, data: sentQuote({ status: "accepted" }) });
    const { w } = await mountDetail(sentQuote({ lock_version: 7 }));
    await button(w, "Marcar aceptado")!.trigger("click");
    const dialog = w.get("[role=dialog]");
    expect(api.quoteAction).not.toHaveBeenCalled();
    await dialog
      .findAll("button")
      .find((b) => b.text() === "Marcar aceptado")!
      .trigger("click");
    await flushPromises();
    expect(api.quoteAction).toHaveBeenCalledWith(expect.any(String), "accept", 7);
    expect(w.emitted("updated")).toHaveLength(1);
  });

  it("rechazar pide confirmación y se puede cancelar req('RF-PR-04')", async () => {
    const { w } = await mountDetail();
    await button(w, "Marcar rechazado")!.trigger("click");
    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Volver")!
      .trigger("click");
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(api.quoteAction).not.toHaveBeenCalled();
  });

  it("con una versión nueva sin enviar, aceptar y rechazar quedan bloqueados req('RF-PR-05')", async () => {
    // Como lo da el servidor: el presupuesto en borrador y la versión enviada, vigente.
    const sent = sentQuote();
    const revised = sentQuote({
      status: "draft",
      has_unsent_version: true,
      current_version: version({ id: "v2", version: 2 }),
    });
    const { w } = await mountDetail(revised, sent.current_version);
    expect(w.get("header").text()).toContain("Enviado");
    expect(w.get("header").text()).not.toContain("Borrador");
    expect(w.find("a[href$='/pdf?version=1']").exists()).toBe(true);
    expect(button(w, "Marcar aceptado")!.attributes("aria-disabled")).toBeDefined();
    expect(button(w, "Marcar rechazado")!.attributes("aria-disabled")).toBeDefined();
    expect(w.text()).toContain("Tienes una versión nueva sin enviar");
    expect(w.text()).toContain("Seguir con la versión");
    expect(button(w, "Modificar")).toBeUndefined();
  });

  it("modificar crea la versión nueva y avisa al padre req('RF-PR-05')", async () => {
    api.quoteAction.mockResolvedValue({ ok: true, data: quote() });
    const { w } = await mountDetail();
    await button(w, "Modificar")!.trigger("click");
    await flushPromises();
    expect(api.quoteAction).toHaveBeenCalledWith(expect.any(String), "revise", 1);
    expect(w.emitted("updated")).toHaveLength(1);
  });

  it("un 409 explica el motivo y pide recargar req('RF-PR-04')", async () => {
    api.quoteAction.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.quoteModified,
    });
    const { w } = await mountDetail();
    await button(w, "Marcar aceptado")!.trigger("click");
    await w
      .get("[role=dialog]")
      .findAll("button")
      .find((b) => b.text() === "Marcar aceptado")!
      .trigger("click");
    await flushPromises();
    expect(w.emitted("refresh")).toHaveLength(1);
    expect(w.find("[role=alert]").exists()).toBe(true);
  });

  it("un rechazado ofrece duplicar como acción principal req('RF-PR-06')", async () => {
    const { w } = await mountDetail(sentQuote({ status: "rejected" }));
    expect(button(w, "Marcar aceptado")).toBeUndefined();
    expect(button(w, "Duplicar")).toBeTruthy();
  });

  it("una versión sustituida se ve en solo lectura con enlace a la vigente req('RF-PR-05')", async () => {
    const q = sentQuote({ in_force_version: 2 });
    const old = version({ state: "superseded", version: 1, missing_send_data: [] });
    const { w } = await mountDetail(q, old);
    expect(w.text()).toContain("ha sido sustituida");
    expect(button(w, "Marcar aceptado")).toBeUndefined();
    expect(button(w, "Modificar")).toBeUndefined();
  });

  it("en solo lectura no hay acciones que escriban req('RN-12')", async () => {
    useQuotesStore().readOnly = true;
    const { w } = await mountDetail();
    expect(button(w, "Marcar aceptado")).toBeUndefined();
    expect(button(w, "Modificar")).toBeUndefined();
    expect(w.text()).toContain("Tu suscripción ha terminado");
    expect(actions(w).findAll("a").length).toBeGreaterThan(0);
    expect(button(w, "Descargar PDF")).toBeTruthy();
  });

  it("descargar y compartir un enviado no piden hoja ni cambian el estado req('RF-PR-08')", async () => {
    const device = stubPdfDevice({ share: true });
    const { w } = await mountDetail();
    await button(w, "Descargar PDF")!.trigger("click");
    await flushPromises();
    await button(w, "Compartir PDF")!.trigger("click");
    await flushPromises();
    expect(device.downloads).toEqual(["P-2026-0015.pdf"]);
    expect(device.shared).toEqual(["P-2026-0015.pdf"]);
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(api.quoteAction).not.toHaveBeenCalled();
    // El PDF ya pedido se aprovecha.
    expect(api.getQuotePdf).toHaveBeenCalledExactlyOnceWith(QUOTE_ID, 1);
  });

  it("al cambiar de versión se pide su PDF, no se reutiliza el anterior req('RF-PR-08')", async () => {
    const device = stubPdfDevice({ share: false });
    const { w } = await mountDetail();
    await button(w, "Descargar PDF")!.trigger("click");
    await flushPromises();
    await w.setProps({ version: version({ state: "superseded", version: 2 }) });
    await button(w, "Descargar PDF")!.trigger("click");
    await flushPromises();
    expect(api.getQuotePdf).toHaveBeenLastCalledWith(QUOTE_ID, 2);
    expect(device.downloads).toEqual(["P-2026-0015.pdf", "P-2026-0015-v2.pdf"]);
  });

  it.each(["rejected", "expired"] as const)(
    "un %s se descarga, pero no se ofrece compartir req('RF-PR-08')",
    async (status) => {
      stubPdfDevice({ share: true });
      const { w } = await mountDetail(sentQuote({ status }));
      expect(button(w, "Descargar PDF")).toBeTruthy();
      expect(button(w, "Compartir PDF")).toBeUndefined();
    },
  );

  it("si el PDF no se puede preparar, lo dice y se puede repetir req('RF-PR-06')", async () => {
    const device = stubPdfDevice({ share: false });
    api.getQuotePdf.mockResolvedValueOnce({ ok: false, status: 500 });
    const { w } = await mountDetail();
    await button(w, "Descargar PDF")!.trigger("click");
    await flushPromises();
    expect(w.text()).toContain("No se ha podido preparar el PDF");
    await button(w, "Descargar PDF")!.trigger("click");
    await flushPromises();
    expect(w.text()).not.toContain("No se ha podido preparar el PDF");
    expect(device.downloads).toHaveLength(1);
  });

  it("el estado se dice con texto, no solo con color req('RNF-10')", async () => {
    const { w } = await mountDetail();
    expect(w.get("h1").text()).toContain("P-2026-0015");
    expect(w.text()).toContain("Enviado");
  });

  it("CA-FA-26: «Facturar» es el primario de un aceptado o facturado en parte req('RF-PR-07') req('RF-FA-10')", async () => {
    for (const status of ["accepted", "partially_invoiced"] as const) {
      const { w } = await mountDetail(sentQuote({ status }));
      const link = actions(w).get("[data-testid=invoice-quote]");
      expect(link.text()).toBe("Facturar");
      expect(link.attributes("href")).toBe(`/presupuestos/${QUOTE_ID}/facturar`);
      const pdf = actions(w)
        .findAll("a")
        .find((a) => a.text() === "Ver PDF");
      expect(pdf?.classes()).toContain("min-h-11");
      wrapper?.unmount();
    }
  });

  it("un facturado enlaza a lo facturado, sin ofrecer facturar req('RF-FA-11')", async () => {
    const { w } = await mountDetail(sentQuote({ status: "invoiced" }));
    expect(w.find("[data-testid=invoice-quote]").exists()).toBe(false);
    const link = actions(w)
      .findAll("a")
      .find((a) => a.text() === "Ver lo facturado");
    expect(link?.attributes("href")).toBe(`/presupuestos/${QUOTE_ID}/facturar`);
  });

  it("en solo lectura no se ofrece facturar req('RN-12')", async () => {
    useQuotesStore().readOnly = true;
    const { w } = await mountDetail(sentQuote({ status: "accepted" }));
    expect(w.find("[data-testid=invoice-quote]").exists()).toBe(false);
  });
});
