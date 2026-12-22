import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";

const api = vi.hoisted(() => ({
  saveInvoiceDraft: vi.fn(),
  getInvoice: vi.fn(),
  getIssueSummary: vi.fn(),
  issueInvoice: vi.fn(),
  deleteInvoiceDraft: vi.fn(),
  getQuoteBilling: vi.fn(),
  correctOverbilling: vi.fn(),
  closeQuoteBilling: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
vi.mock("@/features/profile/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/profile/api")>()),
  getProfessional: vi.fn().mockResolvedValue({ ok: false, status: 0, offline: true }),
}));

import type { FinalPhase, Invoice, InvoiceDraftBody } from "./api";
import InvoiceEditor from "./InvoiceEditor.vue";
import {
  INVOICE_ID,
  invoice,
  invoiceLine,
  invoiceTotals,
  OTHER_ID,
  QUOTE_ID,
  quoteBilling,
  testRouter,
} from "./testing";

let wrapper: VueWrapper | null = null;
const settle = async () => {
  await vi.advanceTimersByTimeAsync(0);
  await nextTick();
};
const money = (s: string) => s.replace(/\s/g, " ");
const fromQuote = { id: QUOTE_ID, number: "P-2026-0015" };

function finalPlan(over: Partial<FinalPhase> = {}): FinalPhase {
  return {
    outcome: "invoice",
    service_base: "1000.00",
    prior_base: "400.00",
    extra_vat: "0.00",
    corrections: [],
    removed_works: [],
    ...over,
  };
}

function finalDraft(over: Partial<Invoice> = {}): Invoice {
  return invoice({
    phase: "final",
    quote: fromQuote,
    recipient_type: "private",
    dwelling_over_two_years: true,
    lines: [
      invoiceLine({ origin: "quote", amount: "1000.00" }),
      invoiceLine({
        position: 2,
        description: "Ya facturado, F-2026-0009",
        quantity: "1",
        unit_price: "-400.00",
        amount: "-400.00",
        origin: "prior_invoice",
        prior_invoice_id: OTHER_ID,
      }),
    ],
    totals: invoiceTotals({ base: "600.00" }),
    final: finalPlan(),
    ...over,
  });
}

async function mountEditor(inv: Invoice) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSessionStore().user = testUser({ can_issue: true, demo_available: true });
  const router = testRouter([
    {
      path: "/facturas/:id",
      name: "invoice",
      component: defineComponent({ setup: () => () => h(InvoiceEditor, { invoice: inv }) }),
    },
  ]);
  await router.push(`/facturas/${inv.id}`);
  wrapper = mount(RouterView, { global: { plugins: [router, pinia] }, attachTo: document.body });
  await settle();
  await settle();
  return { w: wrapper, router };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  api.getQuoteBilling.mockResolvedValue({ ok: true, data: quoteBilling() });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("borrador de un anticipo", () => {
  const advance = () =>
    invoice({
      phase: "advance",
      quote: fromQuote,
      gross_amount: "1100.00",
      lines: [
        invoiceLine({
          description: "Anticipo de Reforma",
          quantity: "1",
          unit_price: "1000.00",
          amount: "1000.00",
          origin: "quote",
        }),
      ],
      totals: invoiceTotals({ base: "1000.00", tax: "100.00", total: "1100.00" }),
    });

  it("CA-FA-28: se cambia lo cobrado y el texto de la línea, no su importe req('RF-FA-10') req('RN-F-12')", async () => {
    let sent: InvoiceDraftBody | null = null;
    api.saveInvoiceDraft.mockImplementation(async (_id: string, body: InvoiceDraftBody) => {
      sent = body;
      return {
        ok: true,
        data: invoice({
          ...advance(),
          gross_amount: body.gross_amount ?? null,
          lock_version: 2,
          lines: [
            invoiceLine({
              description: "Anticipo de Reforma",
              quantity: "1",
              unit_price: "500.00",
              amount: "500.00",
              origin: "quote",
            }),
          ],
          totals: invoiceTotals({ base: "500.00", tax: "50.00", total: "550.00" }),
        }),
      };
    });
    const { w } = await mountEditor(advance());
    expect(w.text()).not.toContain("Añadir línea");
    await w
      .findAll("button")
      .find((b) => b.text() === "Editar")!
      .trigger("click");
    const card = w.get("[data-testid=invoice-line]");
    expect(card.findAll("input")).toHaveLength(1);
    expect(card.text()).toContain("aquí solo se cambia el texto");

    const field = w.get("[data-testid=advance-amount] input");
    expect((field.element as HTMLInputElement).value).toBe("1100,00");
    await field.setValue("550");
    await field.trigger("focusout");
    await settle();
    expect(sent).not.toBeNull();
    expect(sent!.gross_amount).toBe("550");
    // La base y la cuota las da el servidor.
    expect(money(w.text())).toContain("550,00 €");
  });

  it("lo cobrado vacío no se guarda y dice por qué req('RN-F-12')", async () => {
    const { w } = await mountEditor(advance());
    const field = w.get("[data-testid=advance-amount] input");
    await field.setValue("");
    await field.trigger("focusout");
    await settle();
    expect(api.saveInvoiceDraft).not.toHaveBeenCalled();
    expect(w.text()).toContain("Pon lo que te ha pagado el cliente");
  });
});

describe("borrador de la fase final", () => {
  it("CA-FA-30: cita cada factura que resta, en solo lectura req('RF-FA-11') req('RN-F-12')", async () => {
    const { w } = await mountEditor(finalDraft());
    const prior = w.get("[data-testid=prior-lines]");
    expect(prior.text()).toContain("Ya facturado, F-2026-0009");
    expect(prior.find("input").exists()).toBe(false);
  });

  it("CA-FA-31: facturado de más, el primario es «Preparar rectificativa» y abre su borrador req('RN-F-12')", async () => {
    const draft = finalDraft({
      totals: invoiceTotals({ base: "-1000.00" }),
      final: finalPlan({
        outcome: "overbilled",
        corrections: [
          {
            rate: "10",
            base: "-1000.00",
            tax: "-100.00",
            invoices: [{ invoice_id: OTHER_ID, number: "F-2026-0009", base: "-1000.00" }],
          },
        ],
      }),
    });
    api.correctOverbilling.mockResolvedValue({
      ok: true,
      data: { items: [invoice({ id: OTHER_ID, kind: "corrective" })] },
    });
    const { w, router } = await mountEditor(draft);
    const alert = w.get("[data-testid=final-overbilled]");
    expect(money(alert.text())).toContain("Has facturado 1000,00 € más de lo que has hecho.");
    expect(alert.text()).toContain("F-2026-0009");
    expect(w.find("[data-testid=review-issue]").exists()).toBe(false);
    await w.get("[data-testid=prepare-correction]").trigger("click");
    await settle();
    expect(api.correctOverbilling).toHaveBeenCalledWith(INVOICE_ID, 1);
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${OTHER_ID}`);
  });

  it("CA-FA-31: si lo hecho es lo facturado, «Dar la obra por facturada»; con las restas viejas, guarda y repite req('RN-F-12')", async () => {
    const draft = finalDraft({
      totals: invoiceTotals({ base: "0.00" }),
      final: finalPlan({ outcome: "settled" }),
    });
    api.saveInvoiceDraft.mockResolvedValue({ ok: true, data: { ...draft, lock_version: 2 } });
    api.closeQuoteBilling
      .mockResolvedValueOnce({
        ok: false,
        status: 409,
        type: PROBLEM.phaseUnavailable,
        reason: "prior_invoices_changed",
      })
      .mockResolvedValueOnce({ ok: true, data: quoteBilling({ status: "invoiced" }) });
    const { w, router } = await mountEditor(draft);
    expect(w.get("[data-testid=final-settled]").text()).toContain("No queda nada por facturar.");
    await w.get("[data-testid=close-billing]").trigger("click");
    await settle();
    await settle();
    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(1);
    expect(api.closeQuoteBilling).toHaveBeenNthCalledWith(2, QUOTE_ID, {
      final_draft_id: INVOICE_ID,
      lock_version: 2,
    });
    expect(router.currentRoute.value.fullPath).toBe(`/presupuestos/${QUOTE_ID}/facturar`);
  });

  it("si no se puede cerrar, dice el motivo y se queda req('RN-F-12')", async () => {
    api.closeQuoteBilling.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.phaseUnavailable,
      reason: "phase_not_issued",
    });
    const { w, router } = await mountEditor(
      finalDraft({
        totals: invoiceTotals({ base: "0.00" }),
        final: finalPlan({ outcome: "settled" }),
      }),
    );
    await w.get("[data-testid=close-billing]").trigger("click");
    await settle();
    expect(w.text()).toContain("Tienes una factura de esta obra sin emitir.");
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${INVOICE_ID}`);
  });
});

describe("otros borradores de la obra", () => {
  it("CA-FA-32: cada borrador enlaza al otro req('RN-F-13')", async () => {
    api.getQuoteBilling.mockResolvedValue({
      ok: true,
      data: quoteBilling({
        invoices: [
          {
            id: INVOICE_ID,
            kind: "invoice",
            status: "draft",
            phase: "full",
            number: null,
            issue_date: null,
            base: "900.00",
            total: "990.00",
          },
          {
            id: OTHER_ID,
            kind: "invoice",
            status: "draft",
            phase: "full",
            number: null,
            issue_date: null,
            base: "100.00",
            total: "121.00",
          },
        ],
      }),
    });
    const { w } = await mountEditor(invoice({ phase: "full", quote: fromQuote }));
    const siblings = w.get("[data-testid=siblings]");
    expect(siblings.text()).toContain("Esta obra tiene otro borrador sin emitir.");
    const link = siblings.get("a");
    expect(link.attributes("href")).toBe(`/facturas/${OTHER_ID}`);
    expect(link.text()).toContain("Factura completa");
  });

  it("una factura suelta no busca otros borradores req('RF-FA-02')", async () => {
    await mountEditor(invoice());
    expect(api.getQuoteBilling).not.toHaveBeenCalled();
  });
});
