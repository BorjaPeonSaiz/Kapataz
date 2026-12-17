import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";

const api = vi.hoisted(() => ({ getOverdue: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import InvoiceCard from "./InvoiceCard.vue";
import OverdueNotice from "./OverdueNotice.vue";
import { invoiceChips } from "./status";
import { balance, OTHER_ID, summary, testRouter } from "./testing";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

async function mountWith<T>(component: T, props: Record<string, unknown> = {}) {
  const router = testRouter();
  await router.push("/facturas");
  wrapper = mount(component as never, { props: props as never, global: { plugins: [router] } });
  await flushPromises();
  return wrapper;
}

beforeEach(() => vi.clearAllMocks());
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("chips de una factura", () => {
  it("un borrador solo lleva «Borrador» req('RF-FA-01')", () => {
    expect(invoiceChips(summary({ status: "draft", balance: null })).map((c) => c.key)).toEqual([
      "draft",
    ]);
  });

  it("el chip de cobro sale del saldo del servidor, y la vencida dice los días req('RF-FA-06') req('RF-FA-14')", () => {
    const keys = (b: Parameters<typeof balance>[0]) =>
      invoiceChips(summary({ balance: balance(b) })).map((c) => c.key);
    expect(keys({})).toEqual(["pending"]);
    expect(keys({ status: "partially_paid" })).toEqual(["partially_paid"]);
    expect(keys({ status: "paid" })).toEqual(["paid"]);
    expect(keys({ status: "refund_due" })).toEqual(["refund_due"]);
    expect(keys({ status: "nothing_due" })).toEqual(["nothing_due"]);
    const [chip] = invoiceChips(
      summary({ balance: balance({ overdue: "50.00", days_overdue: 4 }) }),
    );
    expect(chip).toMatchObject({ key: "overdue", tone: "danger", days: 4 });
  });

  it("como mucho dos chips: la sustituida no lleva cobro y la rectificativa se dice req('RF-FA-04')", () => {
    expect(
      invoiceChips(summary({ substituted_by: { id: OTHER_ID, number: "R-2026-0001" } })).map(
        (c) => c.key,
      ),
    ).toEqual(["substituted"]);
    expect(invoiceChips(summary({ kind: "corrective" })).map((c) => c.key)).toEqual([
      "pending",
      "corrective",
    ]);
    expect(invoiceChips({ ...summary(), rectified: true }).map((c) => c.key)).toEqual([
      "pending",
      "rectified",
    ]);
  });
});

describe("tarjeta de una factura", () => {
  it("CA-FA-13: un borrador tiene borde discontinuo y «Borrador de factura», sin número req('RF-FA-02')", async () => {
    const w = await mountWith(InvoiceCard, {
      invoice: summary({ status: "draft", number: null, issue_date: null, balance: null }),
    });
    const card = w.get("[data-testid=invoice-card]");
    expect(card.classes()).toContain("border-dashed");
    expect(card.text()).toContain("Borrador de factura");
    expect(card.text()).not.toMatch(/F-\d{4}/);
    expect(card.find("[data-testid=lock]").exists()).toBe(false);
  });

  it("CA-FA-14: una emitida lleva candado con texto accesible, borde continuo y fondo issued-bg req('RF-FA-04')", async () => {
    const w = await mountWith(InvoiceCard, { invoice: summary() });
    const card = w.get("[data-testid=invoice-card]");
    expect(card.classes()).toEqual(expect.arrayContaining(["border-solid", "bg-issued-bg"]));
    expect(card.get("[data-testid=lock]").attributes("aria-hidden")).toBe("true");
    expect(card.get(".sr-only").text()).toContain("Emitida");
    expect(card.text()).toContain("F-2026-0007");
    expect(card.attributes("href")).toBe("/facturas/f1111111-1111-4111-8111-111111111111");
  });

  it("el listado dice «Rectificada» si una rectificativa por diferencias la corrige req('RF-FA-04')", async () => {
    const w = await mountWith(InvoiceCard, { invoice: summary({ rectified: true }) });
    expect(w.text()).toContain("Rectificada");
  });

  it("CA-FA-12: dos facturas con el mismo saldo enseñan lo pendiente solo en una req('RF-FA-06')", async () => {
    const holder = await mountWith(InvoiceCard, {
      invoice: summary({ balance: balance({ pending: "100.00" }) }),
    });
    expect(money(holder.text())).toContain("Quedan 100,00 €");
    const other = await mountWith(InvoiceCard, {
      invoice: summary({
        id: OTHER_ID,
        kind: "corrective",
        number: "R-2026-0001",
        balance: null,
        balance_with: { id: "x", number: "F-2026-0007" },
      }),
    });
    expect(other.text()).not.toContain("Quedan");
    expect(other.text()).toContain("Saldo con F-2026-0007");
  });
});

describe("aviso de vencidas", () => {
  it("CA-FA-10: da el número de facturas y el importe vencido, y lleva al filtro req('RF-FA-14')", async () => {
    api.getOverdue.mockResolvedValue({ ok: true, data: { count: 2, amount: "350.00" } });
    const w = await mountWith(OverdueNotice);
    const notice = w.get("[data-testid=overdue-notice]");
    expect(money(notice.text())).toContain("Tienes 2 facturas vencidas por 350,00 €");
    expect(notice.get("a").attributes("href")).toBe("/facturas?estado=overdue");
    expect(notice.get("a").text()).toBe("Verlas");
  });

  it("sin vencidas, o si no se puede leer, no se ve nada req('RF-FA-14')", async () => {
    api.getOverdue.mockResolvedValue({ ok: true, data: { count: 0, amount: "0.00" } });
    expect((await mountWith(OverdueNotice)).find("[data-testid=overdue-notice]").exists()).toBe(
      false,
    );
    api.getOverdue.mockResolvedValue({ ok: false, status: 500 });
    expect((await mountWith(OverdueNotice)).find("[data-testid=overdue-notice]").exists()).toBe(
      false,
    );
  });
});
