import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import { useSessionStore } from "@/stores/session";
import { testUser } from "@/test/user";

const api = vi.hoisted(() => ({
  getInvoice: vi.fn(),
  getCorrectionOptions: vi.fn(),
  createCorrection: vi.fn(),
  saveCorrectiveDraft: vi.fn(),
  deleteInvoiceDraft: vi.fn(),
  getIssueSummary: vi.fn(),
  issueInvoice: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const customers = vi.hoisted(() => ({ getCustomer: vi.fn() }));
vi.mock("@/features/customers/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/customers/api")>()),
  ...customers,
}));

import type { Invoice } from "./api";
import CorrectionView from "./CorrectionView.vue";
import CorrectiveEditor from "./CorrectiveEditor.vue";
import InvoiceDetail from "./InvoiceDetail.vue";
import {
  balance,
  correctionOptions,
  INVOICE_ID,
  invoice,
  invoiceLine,
  invoiceTotals,
  issuedInvoice,
  issueSummary,
  OTHER_ID,
  testRouter,
} from "./testing";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

async function mountCorrection() {
  const router = testRouter([
    { path: "/facturas/:id/corregir", name: "invoice-correct", component: CorrectionView },
  ]);
  await router.push(`/facturas/${INVOICE_ID}/corregir`);
  wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return { w: wrapper, router };
}
const choose = (w: VueWrapper, cause: string) => w.get(`input[data-cause=${cause}]`).setValue(true);
const prepare = (w: VueWrapper) => w.get("[data-testid=prepare-correction]");

function correctiveDraft(over: Partial<Invoice> = {}): Invoice {
  return invoice({
    id: OTHER_ID,
    kind: "corrective",
    lines: [
      invoiceLine({
        description: "Punto de luz: de 3 a 2 ud",
        quantity: "1",
        unit_price: "-45.00",
        amount: "-45.00",
      }),
    ],
    totals: invoiceTotals({ base: "-45.00", tax: "-9.45", total: "-54.45" }),
    correction: {
      type: "difference",
      invoice_class: "R4",
      reason: "Corrección de cantidades o precios de la factura F-2026-0007",
      rectified: [
        {
          invoice_id: INVOICE_ID,
          number: "F-2026-0007",
          issue_date: "2026-12-17",
          base: null,
          tax: null,
        },
      ],
    },
    ...over,
  });
}

async function mountCorrective(inv: Invoice = correctiveDraft()) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSessionStore().user = testUser({ can_issue: true, demo_available: true });
  const router = testRouter([
    {
      path: "/facturas/:id",
      name: "invoice",
      component: defineComponent({ setup: () => () => h(CorrectiveEditor, { invoice: inv }) }),
    },
  ]);
  await router.push(`/facturas/${inv.id}`);
  wrapper = mount(RouterView, { global: { plugins: [router, pinia] }, attachTo: document.body });
  await flushPromises();
  return { w: wrapper, router };
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.getInvoice.mockResolvedValue({ ok: true, data: issuedInvoice() });
  api.getCorrectionOptions.mockResolvedValue({ ok: true, data: correctionOptions() });
  api.createCorrection.mockResolvedValue({ ok: true, data: correctiveDraft() });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  document.body.innerHTML = "";
});

describe("corregir una factura emitida", () => {
  it("R8-F-12: mientras carga, el título es el de la pantalla, no «Borrador de factura» req('RNF-10')", async () => {
    api.getInvoice.mockReturnValue(new Promise(() => {}));
    const { w } = await mountCorrection();
    expect(w.find("[data-testid=skeleton]").exists()).toBe(true);
    expect(w.get("h1").text()).toBe("Corregir la factura");
  });

  it("CA-FA-39: pregunta qué ha pasado en lenguaje llano; R1 y R4 solo en «Detalles para la gestoría» req('RF-FA-04')", async () => {
    const { w } = await mountCorrection();
    const causes = w.get("[data-testid=causes]");
    expect(causes.text()).toContain("Me equivoqué en una cantidad o en un precio");
    expect(causes.text()).toContain("El cliente no me paga, o está en concurso");
    expect(w.text()).not.toMatch(/R[1-4]/);
    await choose(w, "work_changed");
    const details = w.findAll("button").find((b) => b.text() === "Detalles para la gestoría")!;
    expect(w.find("[data-testid=tax-details]").exists()).toBe(false);
    await details.trigger("click");
    expect(w.get("[data-testid=tax-details]").text()).toContain(
      "Rectificativa R1, por diferencias.",
    );
  });

  it("CA-FA-40: se escribe el valor correcto, sin negativos, y solo va lo que cambia req('RF-FA-04') req('RN-F-03')", async () => {
    const { w, router } = await mountCorrection();
    await choose(w, "wrong_amount");
    const line = w.get("[data-testid=correct-lines] li");
    expect(money(line.text())).toContain("135,00 €");
    expect(w.text()).toContain("No hace falta escribir negativos.");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.createCorrection).not.toHaveBeenCalled();
    expect(w.text()).toContain("No has cambiado nada");

    await line.findAll("input")[1]!.setValue("2");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.createCorrection).toHaveBeenCalledWith(INVOICE_ID, {
      cause: "wrong_amount",
      lines: [{ position: 1, quantity: "2", unit_price: "45.00", discount_pct: null }],
    });
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${OTHER_ID}`);
  });

  it("R8-F-03: un dato mal sin cambiar ningún texto se prepara si cambió el cliente req('RF-FA-04')", async () => {
    const customer = (address: string) => ({
      ok: true,
      data: {
        id: issuedInvoice().customer.id,
        name: "Comunidad Calle Mayor 3",
        tax_id: "H12345678",
        address,
        lock_version: 1,
      },
    });
    api.getInvoice.mockResolvedValue({
      ok: true,
      data: issuedInvoice({
        recipient: { name: "Comunidad Calle Mayor 3", tax_id: "H12345678", address: "C/ Mayor 3" },
      }),
    });
    customers.getCustomer.mockResolvedValue(customer("C/ Mayor 3"));
    const { w } = await mountCorrection();
    await choose(w, "wrong_data");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.createCorrection).not.toHaveBeenCalled();
    expect(w.text()).toContain("No has cambiado la descripción ni el texto de ninguna línea");

    // El domicilio ya se corrigió en la ficha del cliente: la factura nueva lo copia.
    customers.getCustomer.mockResolvedValue(customer("C/ Mayor 5"));
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.createCorrection).toHaveBeenCalledWith(
      INVOICE_ID,
      expect.objectContaining({ cause: "wrong_data", lines: [] }),
    );
  });

  it("un trabajo que no se hizo va sin cantidad req('RF-FA-04')", async () => {
    const { w } = await mountCorrection();
    await choose(w, "work_changed");
    await w.get("[data-testid=correct-lines] input[type=checkbox]").setValue(true);
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.createCorrection).toHaveBeenCalledWith(INVOICE_ID, {
      cause: "work_changed",
      lines: [{ position: 1, quantity: null, unit_price: "45.00", discount_pct: null }],
    });
  });

  it("un anticipo se corrige por lo cobrado de verdad req('RF-FA-04') req('RN-F-12')", async () => {
    api.getCorrectionOptions.mockResolvedValue({
      ok: true,
      data: correctionOptions({ lines: [], gross_amount: "1100.00" }),
    });
    const { w } = await mountCorrection();
    await choose(w, "wrong_amount");
    await w.get("[data-testid=correct-gross] input").setValue("880");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(api.createCorrection).toHaveBeenCalledWith(INVOICE_ID, {
      cause: "wrong_amount",
      gross_amount: "880",
    });
  });

  it("CA-FA-41: un impago no prepara nada y remite a la gestoría req('RF-FA-04')", async () => {
    const { w } = await mountCorrection();
    await choose(w, "unpaid");
    expect(w.get("[data-testid=unpaid]").text()).toContain("Habla con tu gestoría.");
    expect(w.find("[data-testid=prepare-correction]").exists()).toBe(false);
  });

  it("CA-FA-41: subir el IVA a un particular no prepara nada y dice cuánto ingresa él req('RN-F-13')", async () => {
    api.createCorrection.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.correctionUnavailable,
      reason: "vat_increase",
      extraVat: "110.00",
    });
    const { w, router } = await mountCorrection();
    await choose(w, "wrong_vat");
    await prepare(w).trigger("click");
    await flushPromises();
    expect(money(w.text())).toContain("Te tocará ingresar a ti 110,00 €. Habla con tu gestoría.");
    expect(document.activeElement?.textContent).toContain("Te tocará ingresar a ti");
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${INVOICE_ID}/corregir`);
  });

  it("si ya hay un borrador de rectificativa, abre ese req('RF-FA-04')", async () => {
    api.getCorrectionOptions.mockResolvedValue({
      ok: true,
      data: correctionOptions({ draft_id: OTHER_ID }),
    });
    const { router } = await mountCorrection();
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${OTHER_ID}`);
  });

  it("una rectificativa por diferencias remite a la original req('RF-FA-04')", async () => {
    api.getInvoice.mockResolvedValue({
      ok: true,
      data: correctiveDraft({ status: "issued", number: "R-2026-0001" }),
    });
    api.getCorrectionOptions.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.correctionUnavailable,
      reason: "difference_corrective",
    });
    const { w } = await mountCorrection();
    expect(w.text()).toContain("se corrige la factura original");
    expect(w.get("main a[href='/facturas/" + INVOICE_ID + "']").text()).toContain("F-2026-0007");
  });

  it("la ficha emitida lleva «Corregir la factura» en «Más» req('RF-FA-04')", async () => {
    const router = testRouter([
      {
        path: "/facturas/:id",
        name: "invoice",
        component: { render: () => h(InvoiceDetail, { invoice: issuedInvoice() }) },
      },
    ]);
    await router.push(`/facturas/${INVOICE_ID}`);
    wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
    await flushPromises();
    await wrapper.get("button[aria-haspopup]").trigger("click");
    const item = wrapper.findAll("[role=menuitem]").find((i) => i.text() === "Corregir la factura");
    await item!.trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${INVOICE_ID}/corregir`);
  });
});

describe("borrador de una rectificativa", () => {
  it("solo se editan el motivo y la descripción; el motivo es obligatorio req('RF-FA-04')", async () => {
    api.saveCorrectiveDraft.mockImplementation(async (_id: string, body: { reason: string }) => ({
      ok: true,
      data: correctiveDraft({
        lock_version: 2,
        correction: { ...correctiveDraft().correction!, reason: body.reason },
      }),
    }));
    const { w } = await mountCorrective();
    expect(w.findAll("input")).toHaveLength(0);
    expect(w.findAll("textarea")).toHaveLength(2);
    const reason = w.get("[data-testid=corrective-reason]");
    await reason.setValue("");
    await reason.trigger("focusout");
    await flushPromises();
    expect(api.saveCorrectiveDraft).not.toHaveBeenCalled();
    expect(w.text()).toContain("Escribe el motivo: es obligatorio.");

    await reason.setValue("Se quitó un punto de luz");
    await reason.trigger("focusout");
    await flushPromises();
    expect(api.saveCorrectiveDraft).toHaveBeenCalledWith(OTHER_ID, {
      lock_version: 1,
      reason: "Se quitó un punto de luz",
      description: "Instalación eléctrica",
    });
  });

  it("CA-FA-55: «Guardar» guarda el motivo y lo confirma; vacío, lleva a él; si falla, lo dice req('RF-FA-04')", async () => {
    // Salir del campo ya guarda, y «Guardar» lo repite: fallan los dos.
    api.saveCorrectiveDraft.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w } = await mountCorrective();
    const button = w.get("[data-testid=save-draft]");
    const reason = w.get("[data-testid=corrective-reason]");

    await reason.setValue("");
    await button.trigger("click");
    await flushPromises();
    expect(api.saveCorrectiveDraft).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(reason.element);
    expect(w.get("[data-testid=save-status]").text()).toBe("Sin guardar");

    await reason.setValue("Se quitó un punto de luz");
    await button.trigger("click");
    await flushPromises();
    expect(w.get("[data-testid=save-problem]").text()).toContain("No hay conexión.");

    api.saveCorrectiveDraft.mockImplementation(async (_id: string, body: { reason: string }) => ({
      ok: true,
      data: correctiveDraft({
        lock_version: 2,
        correction: { ...correctiveDraft().correction!, reason: body.reason },
      }),
    }));
    await button.trigger("click");
    await flushPromises();
    expect(button.text()).toBe("Guardado");
    expect(w.find("[data-testid=save-problem]").exists()).toBe(false);
  });

  it("CA-FA-55: al confirmar «Guardado» no queda ningún error del guardado anterior req('RF-FA-04')", async () => {
    let release!: () => void;
    api.saveCorrectiveDraft.mockImplementationOnce(
      () => new Promise((r) => (release = () => r({ ok: false, status: 0, offline: true }))),
    );
    const { w } = await mountCorrective();
    const reason = w.get<HTMLTextAreaElement>("[data-testid=corrective-reason]");
    const before = reason.element.value;
    api.saveCorrectiveDraft.mockResolvedValueOnce({
      ok: true,
      data: correctiveDraft({ lock_version: 2 }),
    });
    await reason.setValue("Otro motivo");
    await reason.trigger("focusout");
    await reason.setValue(before);
    await w.get("[data-testid=save-draft]").trigger("click");
    release();
    await flushPromises();
    // El primero pudo llegar al servidor: se manda otra vez aunque el texto sea el de antes.
    expect(api.saveCorrectiveDraft).toHaveBeenCalledTimes(2);
    expect(w.get("[data-testid=save-draft]").text()).toBe("Guardado");
    expect(w.get("[data-testid=save-status]").text()).toBe("Guardado");
    expect(w.findAll("[role=alert]")).toHaveLength(0);
  });

  it("si el guardado sin respuesta sí llegó, no dice «Guardado»: enseña el conflicto req('RF-FA-04')", async () => {
    api.saveCorrectiveDraft.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    const { w } = await mountCorrective();
    const reason = w.get<HTMLTextAreaElement>("[data-testid=corrective-reason]");
    const before = reason.element.value;
    await reason.setValue("Otro motivo");
    await w.get("[data-testid=save-draft]").trigger("click");
    await flushPromises();
    api.saveCorrectiveDraft.mockResolvedValueOnce({
      ok: false,
      status: 409,
      type: PROBLEM.invoiceModified,
    });
    await reason.setValue(before);
    await w.get("[data-testid=save-draft]").trigger("click");
    await flushPromises();
    expect(w.get("[data-testid=save-draft]").text()).toBe("Guardar");
    expect(w.get("[data-testid=save-draft]").attributes("aria-disabled")).toBe("true");
    expect(w.find("[data-testid=conflict]").exists()).toBe(true);
  });

  it("CA-FA-38: la hoja de emisión dice que después habrá que devolver req('RF-FA-04') req('RF-FA-06')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({
        number: "R-2026-0001",
        balance_after: balance({ status: "refund_due", refundable: "54.45", pending: "0.00" }),
      }),
    });
    const { w } = await mountCorrective();
    await w.get("[data-testid=review-issue]").trigger("click");
    await flushPromises();
    const after = w.get("[data-testid=issue-after]");
    expect(money(after.text())).toBe("Después habrá que devolver 54,45 €.");
    expect(w.get("[role=dialog]").text()).toContain("Emitir factura R-2026-0001");
  });

  it("«Empezar de nuevo» borra el borrador y vuelve a «Corregir la factura» req('RF-FA-04')", async () => {
    api.deleteInvoiceDraft.mockResolvedValue({ ok: true, data: null });
    const { w, router } = await mountCorrective();
    await w.get("button[aria-haspopup]").trigger("click");
    await w
      .findAll("[role=menuitem]")
      .find((i) => i.text() === "Empezar de nuevo")!
      .trigger("click");
    const dialog = w.get("[role=dialog]");
    await dialog
      .findAll("button")
      .find((b) => b.text() === "Borrar y empezar de nuevo")!
      .trigger("click");
    await flushPromises();
    expect(api.deleteInvoiceDraft).toHaveBeenCalledWith(OTHER_ID, 1);
    expect(router.currentRoute.value.fullPath).toBe(`/facturas/${INVOICE_ID}/corregir`);
  });

  it("R8-F-02: salir del motivo y «Revisar y emitir» a la vez guardan una sola vez req('RF-FA-04')", async () => {
    let release!: (v: unknown) => void;
    api.saveCorrectiveDraft.mockImplementation(
      (_id: string, body: { reason: string }) =>
        new Promise((r) => {
          release = () =>
            r({
              ok: true,
              data: correctiveDraft({
                lock_version: 2,
                correction: { ...correctiveDraft().correction!, reason: body.reason },
              }),
            });
        }),
    );
    api.getIssueSummary.mockResolvedValue({ ok: true, data: issueSummary() });
    const { w } = await mountCorrective();
    const reason = w.get("[data-testid=corrective-reason]");
    await reason.setValue("Se quitó un punto de luz");
    await reason.trigger("focusout");
    await w.get("[data-testid=review-issue]").trigger("click");
    release(undefined);
    await flushPromises();
    expect(api.saveCorrectiveDraft).toHaveBeenCalledTimes(1);
    expect(w.find("[data-testid=conflict]").exists()).toBe(false);
    expect(w.get("[role=dialog]").text()).toContain("Emitir factura");
  });

  it("R8-F-09: al salir con el motivo sin guardar, guarda; si no puede, pregunta req('RF-FA-04')", async () => {
    api.saveCorrectiveDraft.mockResolvedValue({ ok: false, status: 0, offline: true });
    const { w, router } = await mountCorrective();
    await w.get("[data-testid=corrective-reason]").setValue("Se quitó un punto de luz");
    void router.push("/facturas");
    await flushPromises();
    expect(api.saveCorrectiveDraft).toHaveBeenCalledTimes(1);
    const dialog = w.get("[role=dialog]");
    expect(router.currentRoute.value.name).toBe("invoice");
    await dialog
      .findAll("button")
      .find((b) => b.text() === "Seguir aquí")!
      .trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("invoice");
  });
});
