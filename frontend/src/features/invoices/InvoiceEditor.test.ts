import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import { online } from "@/lib/online";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";

const api = vi.hoisted(() => ({
  saveInvoiceDraft: vi.fn(),
  getInvoice: vi.fn(),
  getIssueSummary: vi.fn(),
  issueInvoice: vi.fn(),
  deleteInvoiceDraft: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const profileApi = vi.hoisted(() => ({ getProfessional: vi.fn() }));
vi.mock("@/features/profile/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/profile/api")>()),
  ...profileApi,
}));
const customersApi = vi.hoisted(() => ({
  getCustomer: vi.fn(),
  updateCustomer: vi.fn(),
  searchCustomers: vi.fn(),
  createCustomer: vi.fn(),
}));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  ...customersApi,
}));

import type { Invoice, InvoiceDraftBody } from "./api";
import InvoiceEditor from "./InvoiceEditor.vue";
import {
  CUSTOMER_ID,
  INVOICE_ID,
  invoice,
  invoiceLine,
  invoiceTotals,
  issuedInvoice,
  issueSummary,
  professional,
  testRouter,
} from "./testing";

let wrapper: VueWrapper | null = null;
const OTHER_CUSTOMER = "c2222222-2222-4222-8222-222222222222";
const ok = (data: Invoice): ApiResult<Invoice> => ({ ok: true, data });
const settle = async () => {
  await vi.advanceTimersByTimeAsync(0);
  await nextTick();
};
const money = (s: string) => s.replace(/\s/g, " ");

/** Servidor falso: importes propios, nunca cantidad × precio (CA-FA-19). */
function echo(current: Invoice, body: InvoiceDraftBody): Invoice {
  return invoice({
    ...current,
    lock_version: body.lock_version + 1,
    description: body.description ?? null,
    recipient_type: body.recipient_type ?? null,
    dwelling_over_two_years: body.dwelling_over_two_years ?? null,
    reverse_charge: body.reverse_charge ?? false,
    withholding_pct: body.withholding_pct ?? null,
    lines: (body.lines ?? []).map((l, i) =>
      invoiceLine({
        position: i + 1,
        description: l.description,
        quantity: l.quantity,
        unit_price: l.unit_price,
        amount: "999.00",
      }),
    ),
    totals: invoiceTotals({ base: "999.00", tax: "209.79", total: "1208.79" }),
  });
}

async function mountEditor(inv: Invoice = invoice(), { canIssue = true } = {}) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSessionStore().user = testUser({ can_issue: canIssue, demo_available: true });
  const router = testRouter([
    {
      path: "/facturas/:id",
      name: "invoice",
      component: defineComponent({
        setup: () => () => h(InvoiceEditor, { invoice: inv, onRefresh: refresh }),
      }),
    },
  ]);
  await router.push(`/facturas/${inv.id}`);
  wrapper = mount(RouterView, { global: { plugins: [router, pinia] }, attachTo: document.body });
  await settle();
  return { w: wrapper, router };
}
const refresh = vi.fn();

const buttonByText = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text() === text);
async function openOptions(w: VueWrapper) {
  await buttonByText(w, "Más opciones")!.trigger("click");
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  api.saveInvoiceDraft.mockImplementation(async (_id: string, body: InvoiceDraftBody) =>
    ok(echo(invoice(), body)),
  );
  api.getIssueSummary.mockResolvedValue({ ok: true, data: issueSummary() });
  api.issueInvoice.mockResolvedValue({ ok: true, data: issuedInvoice() });
  profileApi.getProfessional.mockResolvedValue({ ok: true, data: professional() });
  customersApi.searchCustomers.mockResolvedValue({
    ok: true,
    data: { items: [{ id: OTHER_CUSTOMER, name: "Bar Pepe", tax_id: null }] },
  });
  customersApi.getCustomer.mockResolvedValue({
    ok: true,
    data: { id: CUSTOMER_ID, name: "Comunidad", tax_id: null, address: null, lock_version: 1 },
  });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("editor del borrador de factura", () => {
  it("CA-FA-13: se titula «Borrador de factura» y no enseña número req('RF-FA-02')", async () => {
    const { w } = await mountEditor();
    expect(w.get("h1").text()).toBe("Borrador de factura");
    expect(w.text()).toContain("Sin número hasta que se emita");
    expect(w.text()).not.toMatch(/F-\d{4}-\d{4}/);
  });

  it("CA-FA-15: las cuatro opciones de «Para quién es la obra»; la vivienda alquilada pregunta la antigüedad req('RF-FA-05')", async () => {
    const { w } = await mountEditor(invoice({ recipient_type: null }));
    const fieldset = w.get("fieldset[data-field=recipient_type]");
    const radios = fieldset.findAll<HTMLInputElement>("input[type=radio]");
    expect(radios.map((r) => r.element.value)).toEqual([
      "private",
      "community",
      "rented_dwelling",
      "business",
    ]);
    const dwelling = () => w.find("fieldset[data-field=dwelling_over_two_years]").exists();
    expect(dwelling()).toBe(false);
    await radios[2]!.setValue(true);
    expect(dwelling()).toBe(true);
    await radios[3]!.setValue(true);
    expect(dwelling()).toBe(false);
  });

  it("un borrador de un presupuesto enseña el destinatario sin editarlo, con enlace req('RF-FA-03')", async () => {
    const { w } = await mountEditor(
      invoice({ quote: { id: "q1111111-1111-4111-8111-111111111111", number: "P-2026-0003" } }),
    );
    expect(w.find("fieldset[data-field=recipient_type]").exists()).toBe(false);
    const fixed = w.get("[data-testid=recipient-from-quote]");
    expect(fixed.text()).toContain("P-2026-0003");
    expect(fixed.get("a").attributes("href")).toBe(
      "/presupuestos/q1111111-1111-4111-8111-111111111111",
    );
  });

  it("CA-FA-16: no hay selector de tipo de IVA; el IVA es un resultado req('RF-FA-05') req('RN-F-13')", async () => {
    const { w } = await mountEditor();
    expect(w.find("select").exists()).toBe(false);
    await openOptions(w);
    expect(w.text()).not.toMatch(/tipo de IVA/i);
    expect(money(w.get("[data-testid=invoice-totals]").text())).toContain("IVA 21 %");
  });

  it("CA-FA-17: la inversión solo se ofrece con una empresa req('RF-FA-05')", async () => {
    const business = await mountEditor(invoice({ recipient_type: "business" }));
    await openOptions(business.w);
    expect(business.w.find("[data-testid=reverse-charge]").exists()).toBe(true);
    business.w.unmount();

    const { w } = await mountEditor(invoice({ recipient_type: "private" }));
    await openOptions(w);
    expect(w.find("[data-testid=reverse-charge]").exists()).toBe(false);
  });

  it("CA-FA-17: la garantía solo sale en la completa y en la final req('RF-FA-15')", async () => {
    for (const [phase, shown] of [
      ["full", true],
      ["final", true],
      ["advance", false],
      ["progress", false],
      [null, false],
    ] as const) {
      const { w } = await mountEditor(invoice({ phase }));
      await openOptions(w);
      expect(w.find("[data-testid=guarantee]").exists(), String(phase)).toBe(shown);
      w.unmount();
    }
  });

  it("CA-FA-18: la retención va vacía y ofrece el último porcentaje sin aplicarlo req('RF-FA-05')", async () => {
    const { w } = await mountEditor(invoice({ last_withholding_pct: "15.00" }));
    await openOptions(w);
    const input = w.get<HTMLInputElement>("[data-field=withholding] input");
    expect(input.element.value).toBe("");
    const offer = w.get("[data-testid=last-withholding]");
    expect(offer.text()).toContain("La última vez pusiste un 15 %");
    expect(api.saveInvoiceDraft).not.toHaveBeenCalled();

    await offer.get("button").trigger("click");
    await settle();
    expect(input.element.value).toBe("15");
    expect(api.saveInvoiceDraft.mock.calls[0]![1]).toMatchObject({ withholding_pct: "15" });
  });

  it("CA-FA-18: la oferta no sale con un particular req('RF-FA-05')", async () => {
    const { w } = await mountEditor(
      invoice({ recipient_type: "private", last_withholding_pct: "15.00" }),
    );
    await openOptions(w);
    expect(w.find("[data-testid=last-withholding]").exists()).toBe(false);
  });

  it("CA-FA-19: la SPA no calcula importes: enseña los del servidor aunque no sean cantidad × precio req('RN-02')", async () => {
    const { w } = await mountEditor();
    await w.get("[data-testid=invoice-line] button").trigger("click");
    const price = w.get<HTMLInputElement>("[data-field=unitPrice] input");
    await price.setValue("50");
    await price.trigger("focusout");
    await vi.advanceTimersByTimeAsync(1000);
    await settle();

    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(1);
    const sent = api.saveInvoiceDraft.mock.calls[0]![1] as InvoiceDraftBody;
    expect(sent.lines?.[0]).toMatchObject({ quantity: "3", unit_price: "50" });
    expect(JSON.stringify(sent)).not.toContain("150");
    expect(money(w.get("[data-testid=line-amount]").text())).toBe("999,00 €");
    expect(money(w.get("[data-testid=total]").text())).toBe("1208,79 €");
  });

  it("CA-FA-09: en la cuenta normal «Emitir factura» está deshabilitado con su motivo y el camino a la demostración req('RN-13')", async () => {
    const { w } = await mountEditor(invoice(), { canIssue: false });
    expect(w.find("[data-testid=review-issue]").exists()).toBe(false);
    const issue = w.get("[data-testid=issue-disabled]");
    expect(issue.text()).toContain("Emitir factura");
    expect(issue.attributes("aria-disabled")).toBe("true");
    const reason = w.get(`#${issue.attributes("aria-describedby")!}`);
    expect(reason.text()).toContain("Entrar en la demostración");

    // El resto del borrador se edita igual.
    const description = w.get<HTMLTextAreaElement>("textarea");
    expect(description.attributes("readonly")).toBeUndefined();
    await description.setValue("Otra cosa");
    await description.trigger("focusout");
    await settle();
    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(1);

    await buttonByText(w, "Entrar en la demostración")!.trigger("click");
    expect(w.find("[role=dialog]").exists()).toBe(true);
  });

  it("CA-FA-55: «Guardar» guarda sin esperar y lo confirma, también en la cuenta normal req('RF-FA-01')", async () => {
    const { w } = await mountEditor(invoice(), { canIssue: false });
    const button = w.get("[data-testid=save-draft]");
    expect(button.text()).toBe("Guardar");
    await w.get("textarea").setValue("Otra cosa");
    await button.trigger("click");
    await settle();
    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(1);
    expect(button.text()).toBe("Guardado");
  });

  it("CA-FA-55: si no puede guardar, dice por qué junto al botón; con un conflicto se apaga req('RF-FA-01')", async () => {
    api.saveInvoiceDraft.mockResolvedValueOnce({ ok: false, status: 500, type: PROBLEM.internal });
    const { w } = await mountEditor();
    const button = w.get("[data-testid=save-draft]");
    await w.get("textarea").setValue("Otra cosa");
    await button.trigger("click");
    await settle();
    expect(w.get("[data-testid=save-problem]").text()).toMatch(/^No se ha podido guardar\. \S/);
    expect(button.text()).toBe("Guardar");

    api.saveInvoiceDraft.mockResolvedValueOnce({
      ok: false,
      status: 409,
      type: PROBLEM.invoiceModified,
    });
    await button.trigger("click");
    await settle();
    expect(button.attributes("aria-disabled")).toBe("true");
  });

  it("CA-FA-55: «Guardar» se apaga mientras no se sabe si se emitió req('RNF-08')", async () => {
    api.issueInvoice.mockResolvedValue({ ok: false, status: 0, offline: true });
    api.getInvoice.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w } = await mountEditor();
    await w.get("[data-testid=review-issue]").trigger("click");
    await settle();
    await w.get("[data-testid=sheet-confirm]").trigger("click");
    await settle();
    expect(w.get("[data-testid=save-draft]").attributes("aria-disabled")).toBe("true");
  });

  it("CA-FA-55: con el navegador sin red, «Guardar» se apaga y remite al aviso de arriba req('RF-MO-03')", async () => {
    const { w } = await mountEditor();
    online.value = false;
    await nextTick();
    const button = w.get("[data-testid=save-draft]");
    expect(button.attributes("aria-disabled")).toBe("true");
    expect(button.attributes("aria-describedby")).toBe("offline-notice");
    online.value = true;
  });

  it.each([true, false])(
    "tras «Guardar» (con cambios: %s), una línea nueva no pide el precio al escribir su concepto req('RF-FA-01')",
    async (changes) => {
      const { w } = await mountEditor();
      if (changes) await w.get("textarea").setValue("Otra cosa");
      await w.get("[data-testid=save-draft]").trigger("click");
      await settle();
      expect(w.get("[data-testid=save-draft]").text()).toBe("Guardado");

      await w.get("[data-add-line]").trigger("click");
      await settle();
      await w.get("[data-field=description] input").setValue("Enchufe");
      expect(w.findAll("[aria-invalid=true]")).toHaveLength(0);
    },
  );

  it("CA-FA-20: si falta un dato se ve la lista y no la hoja req('RF-FA-01')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({ missing: ["issuer_tax_id", "recipient_address", "description"] }),
    });
    const { w } = await mountEditor();
    await w.get("[data-testid=review-issue]").trigger("click");
    await settle();
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(w.text()).toContain("NIF");
    expect(w.get("[data-testid=missing-panel]").findAll("button")).toHaveLength(3);
  });

  it("CA-FA-20: «Completar» lleva a «Mis datos» con la vuelta, a la hoja del cliente o al campo req('RF-FA-01')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({ missing: ["issuer_tax_id", "recipient_address", "description"] }),
    });
    const { w, router } = await mountEditor();
    await w.get("[data-testid=review-issue]").trigger("click");
    await settle();
    const complete = () => w.get("[data-testid=missing-panel]").findAll("button");

    // El campo de la pantalla.
    await complete()[2]!.trigger("click");
    await settle();
    expect(document.activeElement).toBe(w.get("textarea").element);

    // La hoja del cliente, con el foco en el domicilio.
    await complete()[1]!.trigger("click");
    await settle();
    expect(customersApi.getCustomer).toHaveBeenCalledWith(CUSTOMER_ID);
    expect(w.find("[role=dialog]").exists()).toBe(true);
    await buttonByText(w, "Volver")!.trigger("click");
    await settle();

    // «Mis datos», con el campo y la vuelta a esta factura.
    await complete()[0]!.trigger("click");
    await settle();
    expect(router.currentRoute.value.name).toBe("profile");
    expect(router.currentRoute.value.query).toEqual({
      campo: "issuer_tax_id",
      volver: `/facturas/${INVOICE_ID}`,
    });
  });

  it("al emitir va a la ficha con el aviso de emitida req('RF-FA-02')", async () => {
    const { w, router } = await mountEditor();
    await w.get("[data-testid=review-issue]").trigger("click");
    await settle();
    await w.get("[data-testid=sheet-confirm]").trigger("click");
    await settle();
    expect(router.currentRoute.value.name).toBe("invoice");
    expect(router.currentRoute.value.query).toEqual({ emitida: "1" });
  });

  it("una factura suelta cambia de cliente y se guarda con el nuevo req('RF-FA-01')", async () => {
    const { w } = await mountEditor();
    await buttonByText(w, "Cambiar de cliente")!.trigger("click");
    await vi.advanceTimersByTimeAsync(300);
    await w.get("[role=option]").trigger("click");
    await w.get("[data-testid=sheet-confirm]").trigger("click");
    await settle();
    await vi.advanceTimersByTimeAsync(1000);

    const body = api.saveInvoiceDraft.mock.calls.at(-1)![1] as InvoiceDraftBody;
    expect(body.customer_id).toBe(OTHER_CUSTOMER);
    expect(customersApi.createCustomer).not.toHaveBeenCalled();
  });

  it("la de un presupuesto no ofrece cambiar de cliente req('RF-FA-03')", async () => {
    const { w } = await mountEditor(
      invoice({ quote: { id: "q1111111-1111-4111-8111-111111111111", number: "P-2026-0003" } }),
    );
    expect(buttonByText(w, "Cambiar de cliente")).toBeUndefined();
  });
});
