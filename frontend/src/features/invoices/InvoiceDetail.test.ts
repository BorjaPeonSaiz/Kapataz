import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";

const api = vi.hoisted(() => ({ getInvoice: vi.fn(), getInvoicePdf: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
// El visor real necesita pdf.js; aquí basta saber qué recibe.
vi.mock("@/features/documents/PdfViewer.vue", () => ({
  default: defineComponent({
    props: { file: Object, label: String, downloadName: String, noDownload: Boolean },
    setup: (props) => () =>
      h("div", {
        "data-testid": "pdf-viewer",
        "data-download": props.noDownload ? "" : props.downloadName,
      }),
  }),
}));

import type { Invoice } from "./api";
import InvoiceDetail from "./InvoiceDetail.vue";
import InvoicePdfView from "./InvoicePdfView.vue";
import { balance, INVOICE_ID, invoice, issuedInvoice, OTHER_ID, testRouter } from "./testing";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

async function mountDetail(inv: Invoice, query = "") {
  const router = testRouter([
    {
      path: "/facturas/:id",
      name: "invoice",
      component: { render: () => h(InvoiceDetail, { invoice: inv }) },
    },
  ]);
  await router.push(`/facturas/${inv.id}${query}`);
  wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return wrapper;
}

async function mountPdf(inv: Invoice) {
  api.getInvoice.mockResolvedValue({ ok: true, data: inv });
  const router = testRouter([
    { path: "/facturas/:id/pdf", name: "invoice-pdf", component: InvoicePdfView },
  ]);
  await router.push(`/facturas/${inv.id}/pdf`);
  wrapper = mount(RouterView, { global: { plugins: [router] }, attachTo: document.body });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  api.getInvoicePdf.mockResolvedValue({ ok: true, data: new Blob(["%PDF"]) });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  document.body.innerHTML = "";
});

describe("ficha de una factura emitida", () => {
  it("CA-FA-14: candado con texto accesible, número y saldo sobre issued-bg, sin nada editable req('RF-FA-04')", async () => {
    const w = await mountDetail(issuedInvoice());
    const title = w.get("h1");
    expect(title.text()).toContain("F-2026-0007");
    expect(title.get(".sr-only").text()).toContain("Emitida");
    expect(title.get("[data-testid=lock]").attributes("aria-hidden")).toBe("true");
    const panel = w.get("[data-testid=balance]");
    expect(panel.classes()).toEqual(expect.arrayContaining(["border-issued", "bg-issued-bg"]));
    expect(money(panel.text())).toContain("Quedan 163,35 €");
    expect(w.find("input, textarea, select").exists()).toBe(false);
    expect(w.text()).not.toContain("Editar");
  });

  it("recién emitida, la banda lo dice, ofrece compartir y el foco va al título req('RF-FA-13')", async () => {
    const w = await mountDetail(issuedInvoice(), "?emitida=1");
    expect(w.text()).toContain("Factura F-2026-0007 emitida.");
    expect(document.activeElement).toBe(w.get("h1").element);
    const share = w.findAll("a").find((a) => a.text() === "Compartir PDF");
    expect(share?.attributes("href")).toBe(`/facturas/${INVOICE_ID}/pdf?compartir=1`);
    // R8-F-15: el aviso sale una vez; al recargar o volver atrás ya no está en la dirección.
    expect(w.vm.$router.currentRoute.value.query).toEqual({});
  });

  it("CA-FA-12: el saldo es el común y enlaza a la factura con la que cuenta req('RF-FA-06')", async () => {
    const w = await mountDetail(
      issuedInvoice({
        settlement: {
          balance: balance({ pending: "60.00", paid: "103.35", status: "partially_paid" }),
          movements: [
            {
              id: "m1",
              kind: "payment",
              amount: "103.35",
              paid_at: "2026-12-18",
              method: "transfer",
              invoice: { id: INVOICE_ID, number: "F-2026-0007" },
              voided_at: null,
            },
          ],
          shared_with: [
            {
              id: OTHER_ID,
              number: "R-2026-0001",
              kind: "corrective",
              correction_type: "difference",
              issue_date: "2026-12-18",
              total: "-20.00",
            },
          ],
          substituted_by: null,
          warn_methods: [],
        },
      }),
    );
    expect(money(w.get("[data-testid=balance]").text())).toContain("Quedan 60,00 €");
    expect(w.get("[data-testid=balance]").find(`a[href='/facturas/${OTHER_ID}']`).text()).toBe(
      "R-2026-0001",
    );
    expect(w.text()).toContain("Rectificada");
    expect(money(w.get("[data-testid=movement]").text())).toContain("Transferencia");
  });

  it("una sustituida remite a la nueva y no enseña saldo req('RF-FA-04')", async () => {
    const inv = issuedInvoice();
    const w = await mountDetail({
      ...inv,
      settlement: { ...inv.settlement!, substituted_by: { id: OTHER_ID, number: "R-2026-0002" } },
    });
    expect(w.text()).toContain("Esta factura se sustituyó por la R-2026-0002.");
    expect(w.find("[data-testid=balance]").exists()).toBe(false);
  });
});

describe("PDF de la factura", () => {
  it("E6: el borrador se ve con su nota, sin compartir ni descargar req('RF-FA-07')", async () => {
    const w = await mountPdf(invoice());
    expect(w.get("h1").text()).toBe("Vista previa del borrador");
    expect(w.text()).toContain("no se puede compartir ni descargar");
    expect(w.find("[data-testid=pdf-actions]").exists()).toBe(false);
    expect(w.get("[data-testid=pdf-viewer]").attributes("data-download")).toBe("");
  });

  it("una emitida se descarga con el número como nombre del fichero req('RF-FA-13')", async () => {
    const w = await mountPdf(issuedInvoice());
    expect(w.get("h1").text()).toContain("F-2026-0007");
    const actions = w.get("[data-testid=pdf-actions]");
    expect(actions.text()).toContain("Descargar PDF");
    expect(w.get("[data-testid=pdf-viewer]").attributes("data-download")).toBe("F-2026-0007.pdf");
    expect(api.getInvoicePdf).toHaveBeenCalledWith(INVOICE_ID);
  });
});
