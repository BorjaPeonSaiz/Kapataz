import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { testRouter } from "@/features/invoices/testing";
import { useChatStore } from "@/stores/chat";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";
import ProposalCard from "./ProposalCard.vue";
import type { Proposal } from "./proposal";
import {
  PROPOSAL_ID,
  PROPOSED_INVOICE_ID,
  problem,
  proposal,
  proposedCorrection,
  proposedDraft,
  proposedInvoice,
  proposedPayment,
} from "./testing";

// Tarjetas de las propuestas de facturas, rectificativas y cobros (docs/08 §12.1, D5).

const NOW = new Date("2026-12-15T10:00:00Z");
const DRAFT_ID = "d2d2d2d2-d2d2-4d2d-8d2d-d2d2d2d2d2d2";
const PAYMENT_ID = "e2e2e2e2-e2e2-4e2e-8e2e-e2e2e2e2e2e2";
let wrapper: VueWrapper | null = null;

const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json" },
  });

const invoiceProposal = (over: Partial<Proposal> = {}) =>
  proposal({ tool: "proponer_factura", quote: null, invoice: proposedInvoice(), ...over });
const correctionProposal = (over: Partial<Proposal> = {}) =>
  proposal({
    tool: "proponer_rectificativa",
    quote: null,
    correction: proposedCorrection(),
    ...over,
  });
const paymentProposal = (over: Partial<Proposal> = {}) =>
  proposal({ tool: "proponer_cobro", quote: null, payment: proposedPayment(), ...over });

const draftResult = (exists = true) => ({
  kind: "invoice" as const,
  id: DRAFT_ID,
  number: null,
  exists,
  invoice_id: exists ? DRAFT_ID : null,
});

async function mountCard(known: Proposal | null) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSessionStore().user = testUser();
  const chat = useChatStore();
  chat.messages = [{ id: 1, role: "assistant", text: "Texto.", proposalId: PROPOSAL_ID }];
  if (known) chat.setProposal(known);
  wrapper = mount(ProposalCard, {
    props: { proposalId: PROPOSAL_ID },
    attachTo: document.body,
    global: { plugins: [pinia, testRouter()] },
  });
  await flushPromises();
  return wrapper;
}

const state = (w: VueWrapper) => w.get("[data-testid='proposal-card']").attributes("data-state");
const button = (w: VueWrapper, text: string) => w.findAll("button").find((b) => b.text() === text);
const announced = (w: VueWrapper) => (w.emitted("announce") ?? []).map(([text]) => text);
async function press(w: VueWrapper, text: string) {
  const target = button(w, text)!;
  target.element.focus();
  await target.trigger("click");
  await flushPromises();
}
const text = (w: VueWrapper) => w.text().replace(/\s+/g, " ");
/** El valor de un dato de la tarjeta (`<dt>` y su `<dd>`). */
const field = (w: VueWrapper, label: string) =>
  w
    .findAll("dt")
    .find((dt) => dt.text() === label)
    ?.element.nextElementSibling?.textContent?.trim();

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"], now: NOW });
  fetchMock.mockReset();
  document.cookie = "kapataz_csrf=token";
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
});

describe("proponer_factura", () => {
  it("CA-FA-51: enseña cliente, presupuesto, fase y totales, y confirma con el primario req('RF-FA-01') req('RN-04')", async () => {
    const w = await mountCard(invoiceProposal());
    expect(w.get("h3").text()).toBe("Preparar la factura para Ana Gil");
    expect(w.get("[data-testid='proposal-note']").text()).toBe(
      "Se guarda como borrador: no se emite.",
    );
    expect(w.get("[data-testid='proposal-customer']").text()).toBe("Ana Gil");
    expect(field(w, "Presupuesto")).toBe("P-2026-0015");
    expect(w.get("[data-testid='proposal-phase']").text()).toBe("Factura completa");
    expect(w.get("[data-testid='proposal-total']").text()).toMatch(/^148,50\s€$/);
    expect(field(w, "IVA")).toMatch(/^13,50\s€$/);
    const confirm = button(w, "Confirmar")!;
    expect(confirm.classes()).toContain("bg-primary");
    expect(confirm.classes()).not.toContain("border-double");
    expect(w.find("[data-testid='proposal-vat-hint']").exists()).toBe(false);
  });

  it("una factura suelta dice de dónde sale cada precio y que el IVA puede cambiar req('RF-FA-01') req('RN-06')", async () => {
    const draft = proposedDraft({
      phase: null,
      lines: [
        {
          description: "Punto de luz",
          quantity: "3",
          unit: "ud",
          unit_price: "45.00",
          discount: null,
          amount: "135.00",
          price_source: "catalog",
        },
      ],
    });
    const invoice = proposedInvoice({ quote: null, phase: null, drafts: [draft] });
    const w = await mountCard(invoiceProposal({ invoice }));
    expect(w.get("[data-testid='proposal-phase']").text()).toBe("Factura suelta");
    expect(w.get("[data-testid='line-origin']").text()).toBe("Del catálogo");
    expect(w.get("[data-testid='proposal-vat-hint']").text()).toBe(
      "El IVA puede cambiar cuando digas en el borrador para quién es la obra.",
    );
  });

  it("con dos tipos de IVA enseña los dos borradores, cada uno con su total req('RF-FA-01')", async () => {
    const invoice = proposedInvoice({
      drafts: [proposedDraft(), proposedDraft({ base: "100.00", tax: "21.00", total: "121.00" })],
    });
    const w = await mountCard(invoiceProposal({ invoice }));
    expect(w.find("[data-testid='proposal-split']").exists()).toBe(true);
    expect(w.findAll("h4").map((h) => h.text())).toEqual(["Borrador 1 de 2", "Borrador 2 de 2"]);
    expect(w.findAll("[data-testid='proposal-total']").map((t) => t.text())).toEqual([
      expect.stringMatching(/^148,50\s€$/),
      expect.stringMatching(/^121,00\s€$/),
    ]);
  });

  it("S8-01: enseña la descripción que acaba en la factura; sin ella, nada req('RN-04')", async () => {
    const invoice = proposedInvoice({
      quote: null,
      phase: null,
      drafts: [proposedDraft({ phase: null, description: "Luces del salón. Tel. 600 000 000" })],
    });
    const w = await mountCard(invoiceProposal({ invoice }));
    expect(w.get("[data-testid='proposal-description']").text()).toBe(
      "Asunto: Luces del salón. Tel. 600 000 000",
    );
    wrapper!.unmount();
    const bare = proposedInvoice({ drafts: [proposedDraft({ description: null })] });
    const v = await mountCard(invoiceProposal({ invoice: bare }));
    expect(v.find("[data-testid='proposal-description']").exists()).toBe(false);
  });

  it("avisa si supera lo que queda por facturar req('RN-F-11')", async () => {
    const invoice = proposedInvoice({
      warnings: [{ code: "exceeds_pending", pending: "100.00", excess: "35.00" }],
    });
    const w = await mountCard(invoiceProposal({ invoice }));
    expect(w.get("[data-warning='exceeds_pending']").text()).toMatch(
      /Quedan 100,00\s€ por facturar; esta factura lo supera en 35,00\s€\./,
    );
  });

  it("CA-FA-51: al confirmar, «Borrador de factura creado» y «Revisar y emitir» con el foco req('RF-FA-01') req('RN-04')", async () => {
    let answer!: (r: Response) => void;
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)));
    const w = await mountCard(invoiceProposal());
    await press(w, "Confirmar");
    expect(button(w, "Creando…")).toBeDefined();
    expect(announced(w)).toEqual(["Creando el borrador de la factura"]);
    answer(json(invoiceProposal({ status: "executed", result: draftResult() })));
    await flushPromises();
    expect(state(w)).toBe("created");
    expect(text(w)).toContain("Borrador de factura creado");
    expect(text(w)).toMatch(/Ana Gil · Total: 148,50\s€/);
    const link = w.get("a");
    expect(link.text()).toBe("Revisar y emitir");
    expect(link.attributes("href")).toBe(`/facturas/${DRAFT_ID}`);
    expect(document.activeElement).toBe(link.element);
    expect(announced(w).at(-1)).toBe("Borrador de factura creado.");
  });

  it("con dos borradores lo dice en plural y no suma los totales req('RF-FA-01') req('RN-02')", async () => {
    const invoice = proposedInvoice({ drafts: [proposedDraft(), proposedDraft()] });
    const w = await mountCard(
      invoiceProposal({ invoice, status: "executed", result: draftResult() }),
    );
    expect(text(w)).toContain("2 borradores de factura creados");
    expect(text(w)).not.toContain("Total:");
    expect(w.get("a").text()).toBe("Revisar y emitir");
  });

  it("CA-FA-53: si el borrador ya no existe, lo dice y no enlaza req('RF-FA-01')", async () => {
    let answer!: (r: Response) => void;
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)));
    const w = await mountCard(invoiceProposal());
    await press(w, "Confirmar");
    answer(json(invoiceProposal({ status: "executed", result: draftResult(false) })));
    await flushPromises();
    expect(w.get("[data-testid='proposal-result-gone']").text()).toBe("Ese borrador ya no existe.");
    expect(w.find("a").exists()).toBe(false);
    expect(document.activeElement).toBe(w.get("h3").element);
  });

  it("CA-FA-53: también al recargar la página req('RF-FA-01')", async () => {
    fetchMock.mockResolvedValue(
      json(invoiceProposal({ status: "executed", result: draftResult(false) })),
    );
    const w = await mountCard(null);
    expect(state(w)).toBe("created");
    expect(text(w)).toContain("Ese borrador ya no existe.");
    expect(w.find("a").exists()).toBe(false);
  });

  it("nada de lo que llega se interpreta como HTML req('RN-05')", async () => {
    const evil = '<b>Ana</b><img src="x">';
    const invoice = proposedInvoice({
      title: `Preparar la factura para ${evil}`,
      customer: { id: "c1", name: evil, is_new: false },
    });
    const w = await mountCard(invoiceProposal({ invoice }));
    expect(w.find("b").exists()).toBe(false);
    expect(w.find("img").exists()).toBe(false);
    expect(w.get("[data-testid='proposal-customer']").text()).toBe(evil);
  });
});

describe("proponer_rectificativa", () => {
  it("enseña motivo, cambios línea a línea, diferencia y saldo req('RF-FA-04') req('RN-04')", async () => {
    const w = await mountCard(correctionProposal());
    expect(w.get("h3").text()).toBe("Corregir la factura F-2026-0012");
    expect(w.get("[data-testid='proposal-note']").text()).toBe(
      "Se guarda como borrador: no se emite.",
    );
    expect(w.get("[data-testid='proposal-cause']").text()).toBe(
      "He hecho un descuento, me han devuelto material o se ha quitado un trabajo",
    );
    expect(w.get("[data-testid='proposal-reason']").text()).toBe(
      "Motivo: Un punto de luz no se hizo.",
    );
    expect(w.get("[data-testid='proposal-changes']").text().replace(/\s+/g, " ")).toBe(
      "Punto de luz: era 3 × 45,00 €; tiene que ser 2 × 45,00 €.",
    );
    expect(text(w)).toContain("Diferencia");
    // Un importe negativo se lee «menos», no solo con el signo (docs/08 §13).
    expect(w.get("[data-testid='proposal-total'] .sr-only").text().replace(/\s/g, " ")).toBe(
      "menos 49,50 €",
    );
    expect(w.get("[data-testid='proposal-total']").text()).toMatch(/−49,50\s€$/);
    expect(w.get("[data-testid='proposal-balance']").text()).toMatch(
      /^Después quedarán 99,00\s€ por cobrar\.$/,
    );
    const confirm = button(w, "Confirmar")!;
    expect(confirm.classes()).toContain("bg-primary");
    expect(confirm.classes()).not.toContain("border-double");
  });

  it("dice qué cambia sin líneas: anularla entera o corregir los datos req('RF-FA-04')", async () => {
    const whole = proposedCorrection({
      cause: "not_due",
      correction_type: "substitution",
      changes: [],
      balance_after: { status: "refund_due", pending: "0.00", refundable: "148.50" },
    });
    const w = await mountCard(correctionProposal({ correction: whole }));
    expect(w.get("[data-testid='proposal-changes']").text()).toBe(
      "Se anula entera, por el importe completo.",
    );
    expect(text(w)).toContain("Total de la que la sustituye");
    expect(w.get("[data-testid='proposal-balance']").text()).toMatch(
      /^Después habrá que devolver 148,50\s€\.$/,
    );
    wrapper!.unmount();
    const data = proposedCorrection({ cause: "wrong_data", changes: [] });
    const v = await mountCard(correctionProposal({ correction: data }));
    expect(v.get("[data-testid='proposal-changes']").text()).toBe(
      "Se corrigen los datos de la factura; los importes no cambian.",
    );
  });

  it("S8-02: en un anticipo dice lo facturado y lo cobrado de verdad, no que nada cambia req('RF-FA-04')", async () => {
    const correction = proposedCorrection({
      cause: "wrong_amount",
      changes: [],
      advance: { invoiced: "500.00", collected: "400.00" },
    });
    const w = await mountCard(correctionProposal({ correction }));
    expect(w.get("[data-testid='proposal-changes']").text()).toMatch(
      /^Del anticipo se facturaron 500,00\s€; lo cobrado de verdad es 400,00\s€\.$/,
    );
    expect(text(w)).not.toContain("los importes no cambian");
  });

  it("una línea que no se hizo lo dice así req('RF-FA-04')", async () => {
    const correction = proposedCorrection({
      changes: [
        {
          description: "Punto de luz",
          quantity_before: "3",
          unit_price_before: "45.00",
          quantity_after: null,
          unit_price_after: "45.00",
        },
      ],
    });
    const w = await mountCard(correctionProposal({ correction }));
    expect(w.get("[data-testid='proposal-changes']").text().replace(/\s+/g, " ")).toBe(
      "Punto de luz: era 3 × 45,00 €; no se hizo.",
    );
  });

  it("CA-FA-51: al confirmar, «Borrador de rectificativa creado» y «Revisar y emitir» req('RF-FA-04') req('RN-04')", async () => {
    fetchMock.mockResolvedValue(
      json(correctionProposal({ status: "executed", result: draftResult() })),
    );
    const w = await mountCard(correctionProposal());
    await press(w, "Confirmar");
    expect(announced(w)[0]).toBe("Creando el borrador de la rectificativa");
    expect(text(w)).toContain("Borrador de rectificativa creado");
    expect(text(w)).toContain("Corrige la F-2026-0012");
    expect(w.get("a").attributes("href")).toBe(`/facturas/${DRAFT_ID}`);
    expect(w.get("a").text()).toBe("Revisar y emitir");
    expect(announced(w).at(-1)).toBe("Borrador de rectificativa creado.");
  });
});

describe("proponer_cobro", () => {
  it("enseña factura, cliente, importe, fecha, forma y lo que quedará req('RF-FA-06') req('RN-04')", async () => {
    const w = await mountCard(paymentProposal());
    expect(w.get("h3").text()).toBe("Apuntar un cobro de 100,00 €");
    expect(w.get("[data-testid='proposal-note']").text()).toBe(
      "Se apunta al confirmar. Si te equivocas, lo anulas desde la factura.",
    );
    expect(field(w, "Factura")).toBe("F-2026-0012");
    expect(field(w, "Cliente")).toBe("Ana Gil");
    expect(w.get("[data-testid='proposal-amount']").text()).toMatch(/^100,00\s€$/);
    expect(field(w, "Fecha")).toBe("15/12/2026");
    expect(field(w, "Forma de pago")).toBe("Transferencia");
    expect(w.get("[data-testid='proposal-balance']").text()).toMatch(
      /^Después quedarán 48,50\s€ por cobrar\.$/,
    );
    expect(w.find("[data-warning='method']").exists()).toBe(false);
  });

  it("si lo paga todo, lo dice; con efectivo al 10 %, avisa sin impedir req('RN-F-13') req('RF-FA-06')", async () => {
    const payment = proposedPayment({
      method: "cash",
      method_warning: true,
      pending_after: "0.00",
    });
    const w = await mountCard(paymentProposal({ payment }));
    expect(w.get("[data-testid='proposal-balance']").text()).toBe(
      "Con este cobro, la factura queda cobrada.",
    );
    expect(w.get("[data-warning='method']").text()).toContain(
      "Con efectivo puedes perderlo. Pregunta a tu gestoría.",
    );
    expect(button(w, "Confirmar")!.attributes("aria-disabled")).toBeUndefined();
  });

  it("al confirmar, «Cobro apuntado» y «Ver la factura» req('RF-FA-06') req('RN-04')", async () => {
    let answer!: (r: Response) => void;
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)));
    const w = await mountCard(paymentProposal());
    await press(w, "Confirmar");
    expect(button(w, "Apuntando…")).toBeDefined();
    expect(announced(w)).toEqual(["Apuntando el cobro"]);
    const result = {
      kind: "payment" as const,
      id: PAYMENT_ID,
      number: null,
      exists: true,
      invoice_id: PROPOSED_INVOICE_ID,
    };
    answer(json(paymentProposal({ status: "executed", result })));
    await flushPromises();
    expect(text(w)).toContain("Cobro apuntado");
    expect(text(w)).toMatch(/100,00\s€ de la factura F-2026-0012/);
    const link = w.get("a");
    expect(link.text()).toBe("Ver la factura");
    expect(link.attributes("href")).toBe(`/facturas/${PROPOSED_INVOICE_ID}`);
    expect(document.activeElement).toBe(link.element);
    expect(announced(w).at(-1)).toBe("Cobro apuntado.");
  });

  it("si falla, dice que no se ha apuntado nada req('RNF-08')", async () => {
    fetchMock.mockResolvedValue(problem(503, "error-interno"));
    const w = await mountCard(paymentProposal());
    await press(w, "Confirmar");
    expect(w.get("[role='alert']").text()).toBe(
      "No se ha podido apuntar el cobro. No se ha guardado nada. Inténtalo de nuevo.",
    );
  });
});

describe("cargas que no se entienden", () => {
  it("una carga de otra herramienta o incompleta no se puede confirmar req('RN-04')", async () => {
    for (const raw of [
      paymentProposal({ payment: null, invoice: proposedInvoice() }),
      invoiceProposal({ invoice: proposedInvoice({ drafts: [] }) }),
      // Una carga de antes de S8-01, sin la descripción del borrador.
      invoiceProposal({
        invoice: proposedInvoice({
          drafts: [{ ...proposedDraft(), description: undefined } as never],
        }),
      }),
      correctionProposal({
        correction: { ...proposedCorrection(), balance_after: null } as never,
      }),
    ]) {
      fetchMock.mockResolvedValueOnce(json(raw));
      const w = await mountCard(null);
      expect(state(w)).toBe("gone");
      expect(w.findAll("button")).toHaveLength(0);
      w.unmount();
      wrapper = null;
    }
  });
});
