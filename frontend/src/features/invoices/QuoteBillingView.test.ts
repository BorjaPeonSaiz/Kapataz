import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({ getQuoteBilling: vi.fn(), invoiceQuote: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import QuoteBillingView from "./QuoteBillingView.vue";
import {
  INVOICE_ID,
  invoice,
  OTHER_ID,
  QUOTE_ID,
  QUOTE_LINE_ID,
  quoteBilling,
  testRouter,
} from "./testing";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

async function mountView() {
  const router = testRouter([
    { path: "/presupuestos/:id/facturar", name: "quote-billing", component: QuoteBillingView },
  ]);
  await router.push(`/presupuestos/${QUOTE_ID}/facturar`);
  wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return { w: wrapper, router };
}
const radio = (w: VueWrapper, phase: string) => w.get(`input[data-phase=${phase}]`);
async function choose(w: VueWrapper, phase: string) {
  await radio(w, phase).setValue(true);
}
const prepare = (w: VueWrapper) => w.get("[data-testid=prepare]");

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.getQuoteBilling.mockResolvedValue({ ok: true, data: quoteBilling() });
  api.invoiceQuote.mockResolvedValue({
    ok: true,
    data: { items: [invoice({ phase: "advance" })] },
  });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  document.body.innerHTML = "";
});

describe("facturar un presupuesto", () => {
  it("enseña presupuestado, facturado, pendiente y diferencia, con las facturas enlazadas req('RF-FA-11')", async () => {
    api.getQuoteBilling.mockResolvedValue({
      ok: true,
      data: quoteBilling({
        invoices: [
          {
            id: OTHER_ID,
            kind: "invoice",
            status: "issued",
            phase: "advance",
            number: "F-2026-0009",
            issue_date: "2026-12-10",
            base: "400.00",
            total: "440.00",
          },
        ],
      }),
    });
    const { w } = await mountView();
    const summary = money(w.get("[data-testid=billing-summary]").text());
    expect(summary).toContain("1000,00 €");
    // La diferencia negativa se lee «menos», no va solo con un signo.
    expect(w.get("[data-row=difference]").text()).toContain("menos");
    const link = w.get("[data-testid=billing-invoices] a");
    expect(link.attributes("href")).toBe(`/facturas/${OTHER_ID}`);
    expect(link.text()).toContain("Anticipo · F-2026-0009");
  });

  it("CA-FA-27: una fase que no se puede preparar se ve deshabilitada con su motivo req('RF-FA-10')", async () => {
    const { w } = await mountView();
    const final = radio(w, "final");
    expect(final.attributes("disabled")).toBeDefined();
    const help = document.getElementById(final.attributes("aria-describedby")!);
    expect(help?.textContent).toContain("No hay ningún anticipo ni certificación emitidos");
  });

  it("CA-FA-28: el anticipo pide solo lo cobrado, con IVA, y abre el borrador req('RF-FA-10') req('RN-F-12')", async () => {
    const { w, router } = await mountView();
    await choose(w, "advance");
    const field = w.get("[data-testid=advance-amount] input");
    // Un solo campo: lo cobrado.
    expect(w.findAll("input:not([type=radio])")).toHaveLength(1);
    expect(w.text()).toContain("Con IVA incluido");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.invoiceQuote).not.toHaveBeenCalled();
    expect(w.text()).toContain("Pon lo que te ha pagado el cliente");

    await field.setValue("1.100,00");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.invoiceQuote).toHaveBeenCalledWith(QUOTE_ID, {
      phase: "advance",
      reverse_charge: false,
      gross_amount: "1100.00",
    });
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${INVOICE_ID}`);
  });

  it("CA-FA-29: la certificación enseña lo presupuestado, lo certificado y lo que queda, y manda solo lo hecho req('RF-FA-10')", async () => {
    const { w } = await mountView();
    await choose(w, "progress");
    const lines = w.get("[data-testid=progress-lines]");
    const first = lines.findAll("li")[0]!;
    expect(first.text()).toContain("Presupuestado");
    expect(first.text()).toContain("24 m²");
    expect(first.text()).toContain("10 m²");
    expect(first.text()).toContain("14 m²");
    await first
      .findAll("button")
      .find((b) => b.text() === "Todo lo que queda")!
      .trigger("click");
    expect((first.get("input").element as HTMLInputElement).value).toBe("14");

    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.invoiceQuote).toHaveBeenCalledWith(QUOTE_ID, {
      phase: "progress",
      reverse_charge: false,
      lines: [{ quote_line_id: QUOTE_LINE_ID, quantity: "14" }],
    });
  });

  it("la certificación sin nada hecho no se prepara y lo dice req('RF-FA-10')", async () => {
    const { w } = await mountView();
    await choose(w, "progress");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.invoiceQuote).not.toHaveBeenCalled();
    expect(w.text()).toContain("Pon lo hecho en al menos una línea.");
  });

  it("CA-FA-32: con dos tipos de IVA avisa antes de crear los dos borradores req('RN-F-13')", async () => {
    const phases = quoteBilling().phases.map((p) =>
      p.phase === "full" ? { ...p, separate_outside: true } : p,
    );
    api.getQuoteBilling.mockResolvedValue({ ok: true, data: quoteBilling({ phases }) });
    api.invoiceQuote.mockResolvedValue({
      ok: true,
      data: { items: [invoice({ phase: "full" }), invoice({ id: OTHER_ID, phase: "full" })] },
    });
    const { w, router } = await mountView();
    await choose(w, "full");
    expect(w.get("[data-testid=split-note]").text()).toContain("Se van a preparar dos facturas");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.invoiceQuote).not.toHaveBeenCalled();
    const dialog = w.get("[role=dialog]");
    expect(dialog.text()).toContain("la obra al 10 % y lo que solo vendes, al 21 %");
    await dialog
      .findAll("button")
      .find((b) => b.text() === "Preparar las dos")!
      .trigger("click");
    await flushPromises();
    expect(api.invoiceQuote).toHaveBeenCalledTimes(1);
    // Se abre el de la obra, que va primero.
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${INVOICE_ID}`);
  });

  it("si el servidor no deja preparar la fase, dice por qué y vuelve a leer la obra req('RF-FA-10')", async () => {
    api.invoiceQuote.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.phaseUnavailable,
      reason: "phase_not_issued",
    });
    const { w } = await mountView();
    await choose(w, "full");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(w.text()).toContain("Tienes una factura de esta obra sin emitir.");
    expect(api.getQuoteBilling).toHaveBeenCalledTimes(2);
  });

  it("una obra facturada lo dice y no ofrece preparar nada req('RF-FA-11')", async () => {
    api.getQuoteBilling.mockResolvedValue({
      ok: true,
      data: quoteBilling({ status: "invoiced" }),
    });
    const { w } = await mountView();
    expect(w.text()).toContain("La obra está facturada.");
    expect(w.find("[data-testid=billing-phases]").exists()).toBe(false);
  });
});
