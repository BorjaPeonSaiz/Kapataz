import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, ref } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { RouterView } from "vue-router";
import { PROBLEM } from "@/api/problem";
import { online } from "@/lib/online";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({
  registerMovement: vi.fn(),
  getInvoice: vi.fn(),
  voidMovement: vi.fn(),
  getClaim: vi.fn(),
  getInvoiceHistory: vi.fn(),
  getInvoicePdf: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import type { Invoice, Movement } from "./api";
import InvoiceDetail from "./InvoiceDetail.vue";
import { balance, INVOICE_ID, issuedInvoice, OTHER_ID, testRouter } from "./testing";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

function movement(over: Partial<Movement> = {}): Movement {
  return {
    id: "m1",
    kind: "payment",
    amount: "100.00",
    paid_at: "2026-12-17",
    method: "transfer",
    invoice: { id: INVOICE_ID, number: "F-2026-0007" },
    voided_at: null,
    ...over,
  };
}

function withSettlement(
  b: Parameters<typeof balance>[0],
  extra: Partial<NonNullable<Invoice["settlement"]>> = {},
): Invoice {
  const inv = issuedInvoice();
  return { ...inv, settlement: { ...inv.settlement!, balance: balance(b), ...extra } };
}

/** La ficha dentro de un padre que, como InvoiceView, sustituye la factura al actualizarse. */
async function mountDetail(inv: Invoice, { readOnly = false } = {}) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useQuotesStore().readOnly = readOnly;
  const current = ref(inv);
  const router = testRouter([
    {
      path: "/facturas/:id",
      name: "invoice",
      component: defineComponent({
        setup: () => () =>
          h(InvoiceDetail, {
            invoice: current.value,
            onUpdated: (next: Invoice) => (current.value = next),
          }),
      }),
    },
  ]);
  await router.push(`/facturas/${inv.id}`);
  wrapper = mount(RouterView, { global: { plugins: [router, pinia] }, attachTo: document.body });
  await flushPromises();
  return wrapper;
}

const button = (w: VueWrapper, text: string) =>
  w.findAll("button").find((b) => b.text().startsWith(text));
const sheet = () => document.querySelector<HTMLElement>("[role=dialog]");
const confirm = async (w: VueWrapper) => {
  await w.get("[data-testid=sheet-confirm]").trigger("click");
  await flushPromises();
};

beforeEach(() => {
  vi.clearAllMocks();
  api.getInvoicePdf.mockResolvedValue({ ok: true, data: new Blob(["%PDF"]) });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("acción principal según el saldo", () => {
  it("CA-FA-33: con algo por cobrar, «Apuntar cobro»; sin nada, «Compartir PDF» es el primario req('RF-FA-06')", async () => {
    const w = await mountDetail(withSettlement({}));
    expect(button(w, "Apuntar cobro")).toBeDefined();
    const share = w.findAll("a").find((a) => a.text() === "Compartir PDF");
    expect(share?.classes()).not.toContain("bg-primary");
    wrapper?.unmount();

    const paid = await mountDetail(withSettlement({ status: "paid", pending: "0.00" }));
    expect(button(paid, "Apuntar cobro")).toBeUndefined();
    const primary = paid.findAll("a").find((a) => a.text() === "Compartir PDF");
    expect(primary?.classes()).toContain("bg-primary");
  });

  it("CA-FA-38: tras rectificar a la baja una cobrada se lee «Hay que devolver» y se apunta la devolución req('RF-FA-06') req('RF-FA-04')", async () => {
    const w = await mountDetail(
      withSettlement({ status: "refund_due", pending: "0.00", refundable: "121.00" }),
    );
    expect(money(w.get("[data-testid=balance]").text())).toContain("Hay que devolver 121,00 €");
    await button(w, "Apuntar devolución")!.trigger("click");
    expect(sheet()?.textContent).toContain("Apuntar devolución");
    const amount = w.get<HTMLInputElement>('[data-field="amount"] input');
    expect(amount.element.value).toBe("121,00");
  });

  it("en solo lectura o sustituida no se cobra ni se anula req('RN-12')", async () => {
    const w = await mountDetail(withSettlement({}, { movements: [movement()] }), {
      readOnly: true,
    });
    expect(button(w, "Apuntar cobro")).toBeUndefined();
    expect(button(w, "Anular")).toBeUndefined();
    wrapper?.unmount();
    const gone = await mountDetail(
      withSettlement({}, { substituted_by: { id: OTHER_ID, number: "R-2026-0002" } }),
    );
    expect(button(gone, "Apuntar cobro")).toBeUndefined();
  });
});

describe("hoja del cobro", () => {
  it("CA-FA-34: propone lo que toca cobrar, no marca la forma de pago y no admite una fecha futura req('RN-F-10')", async () => {
    const w = await mountDetail(withSettlement({ pending: "163.35", due_now: "150.00" }));
    await button(w, "Apuntar cobro")!.trigger("click");
    expect(w.get<HTMLInputElement>('[data-field="amount"] input').element.value).toBe("150,00");
    expect(money(w.get("[data-testid=payment-intro]").text())).toContain("150,00 €");
    expect(w.findAll<HTMLInputElement>("input[type=radio]").some((r) => r.element.checked)).toBe(
      false,
    );

    await w.get('[data-field="date"] input').setValue("2999-01-01");
    await w.get("input[type=radio][value=transfer]").setValue(true);
    await confirm(w);

    expect(w.text()).toContain("La fecha no puede ser posterior a hoy.");
    expect(api.registerMovement).not.toHaveBeenCalled();
  });

  it("sin forma de pago no se envía req('RN-F-10')", async () => {
    const w = await mountDetail(withSettlement({}));
    await button(w, "Apuntar cobro")!.trigger("click");
    await confirm(w);
    expect(w.text()).toContain("Elige la forma de pago.");
    expect(api.registerMovement).not.toHaveBeenCalled();
  });

  it("CA-FA-35: al 10 %, efectivo y Bizum avisan cada uno y dejan guardar req('RN-F-13')", async () => {
    api.registerMovement.mockResolvedValue({
      ok: true,
      data: withSettlement({ status: "partially_paid", pending: "63.35", paid: "100.00" }),
    });
    const w = await mountDetail(withSettlement({}, { warn_methods: ["cash", "bizum"] }));
    await button(w, "Apuntar cobro")!.trigger("click");
    await w.get("input[type=radio][value=card]").setValue(true);
    expect(w.find("[data-testid=method-warning]").exists()).toBe(false);
    await w.get("input[type=radio][value=bizum]").setValue(true);
    expect(w.get("[data-testid=method-warning]").text()).toContain("no nombra Bizum");
    await w.get("input[type=radio][value=cash]").setValue(true);
    expect(w.get("[data-testid=method-warning]").text()).toContain("Con efectivo puedes perderlo");
    await w.get('[data-field="amount"] input').setValue("100");

    await confirm(w);

    expect(api.registerMovement).toHaveBeenCalledWith(INVOICE_ID, {
      kind: "payment",
      amount: "100",
      paid_at: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
      method: "cash",
    });
    expect(sheet()).toBeNull();
    expect(money(w.get("[data-testid=notice]").text())).toContain(
      "Cobro apuntado. Quedan 63,35 €.",
    );
    expect(money(w.get("[data-testid=balance]").text())).toContain("Quedan 63,35 €");
  });

  it("CA-FA-36: un cobro de más se rechaza con lo que queda y el foco en el importe req('RN-F-10')", async () => {
    api.registerMovement.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.paymentExceedsPending,
      pending: "120.00",
    });
    const w = await mountDetail(withSettlement({}));
    await button(w, "Apuntar cobro")!.trigger("click");
    await w.get('[data-field="amount"] input').setValue("200");
    await w.get("input[type=radio][value=transfer]").setValue(true);

    await confirm(w);

    expect(money(w.text())).toContain("Quedan 120,00 € por cobrar. Pon esa cantidad o una menor.");
    expect(document.activeElement).toBe(w.get('[data-field="amount"] input').element);
    expect(sheet()).not.toBeNull();
  });

  it("un cobro que salda la factura lo dice req('RN-F-10')", async () => {
    api.registerMovement.mockResolvedValue({
      ok: true,
      data: withSettlement({ status: "paid", pending: "0.00", paid: "163.35" }),
    });
    const w = await mountDetail(withSettlement({}));
    await button(w, "Apuntar cobro")!.trigger("click");
    await w.get("input[type=radio][value=card]").setValue(true);
    await confirm(w);
    expect(w.get("[data-testid=notice]").text()).toContain("Cobro apuntado. Factura cobrada.");
  });
});

describe("cobro con la conexión cortada (S10-47)", () => {
  const LOST = { ok: false, status: 0, offline: true };
  async function send(w: VueWrapper) {
    await button(w, "Apuntar cobro")!.trigger("click");
    await w.get('[data-field="amount"] input').setValue("100");
    await w.get("input[type=radio][value=transfer]").setValue(true);
    const date = w.get<HTMLInputElement>('[data-field="date"] input').element.value;
    api.registerMovement.mockResolvedValue(LOST);
    return { date };
  }
  const paid = (date: string, id = "m9") =>
    withSettlement(
      { status: "partially_paid", pending: "63.35", paid: "100.00" },
      { movements: [movement({ id, paid_at: date })] },
    );

  it("si se apuntó y solo se perdió la respuesta, no se repite req('RN-F-10') req('RF-MO-03')", async () => {
    const w = await mountDetail(withSettlement({}));
    const { date } = await send(w);
    api.getInvoice.mockResolvedValue({ ok: true, data: paid(date) });
    await confirm(w);
    expect(api.registerMovement).toHaveBeenCalledTimes(1);
    expect(sheet()).toBeNull();
    expect(money(w.get("[data-testid=notice]").text())).toContain("Quedan 63,35 €.");
  });

  it("mientras no se sepa, el botón comprueba en vez de apuntar otra vez req('RN-F-10') req('RF-MO-03')", async () => {
    const w = await mountDetail(withSettlement({}));
    const { date } = await send(w);
    api.getInvoice.mockResolvedValueOnce(LOST);
    await confirm(w);
    expect(sheet()!.textContent).toContain("no sabemos si se ha apuntado");
    expect(w.get("[data-testid=sheet-confirm]").text()).toBe("Comprobar");
    api.getInvoice.mockResolvedValueOnce({ ok: true, data: paid(date) });
    await confirm(w);
    expect(api.registerMovement).toHaveBeenCalledTimes(1);
    expect(sheet()).toBeNull();
  });

  it("si no se apuntó, lo dice y deja repetir; uno igual de antes no cuenta req('RN-F-10') req('RF-MO-03')", async () => {
    const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Madrid" }).format();
    const before = paid(today, "m1");
    const w = await mountDetail(before);
    await send(w);
    api.getInvoice.mockResolvedValue({ ok: true, data: before });
    await confirm(w);
    expect(sheet()!.textContent).toContain("no se ha apuntado. Inténtalo de nuevo");
    expect(w.get("[data-testid=sheet-confirm]").text()).toBe("Apuntar cobro");
    api.registerMovement.mockResolvedValue({ ok: true, data: before });
    await confirm(w);
    expect(api.registerMovement).toHaveBeenCalledTimes(2);
  });

  it("sin conexión no se puede apuntar req('RF-MO-03')", async () => {
    const w = await mountDetail(withSettlement({}));
    await send(w);
    online.value = false;
    await flushPromises();
    await confirm(w);
    online.value = true;
    expect(api.registerMovement).not.toHaveBeenCalled();
  });
});

describe("cobros apuntados", () => {
  it("CA-FA-37: un anulado sigue en la lista con «Anulado el…», atenuado y sin «Anular» req('RN-F-10')", async () => {
    const w = await mountDetail(
      withSettlement(
        {},
        {
          movements: [
            movement({ id: "m1", voided_at: "2026-12-18T09:00:00Z" }),
            movement({ id: "m2", invoice: { id: OTHER_ID, number: "R-2026-0001" } }),
          ],
        },
      ),
    );
    const [voided, other] = w.findAll("[data-testid=movement]");
    expect(voided!.text()).toContain("Anulado el 18/12/2026");
    expect(voided!.classes()).toContain("text-muted");
    expect(voided!.find("button").exists()).toBe(false);
    expect(other!.text()).toContain("en R-2026-0001");
    expect(other!.get("button").text()).toContain("del 17/12/2026");
  });

  it("anular pide confirmación y deja la factura al día req('RN-F-10')", async () => {
    api.voidMovement.mockResolvedValue({
      ok: true,
      data: withSettlement({}, { movements: [movement({ voided_at: "2026-12-18T09:00:00Z" })] }),
    });
    const w = await mountDetail(withSettlement({}, { movements: [movement()] }));
    await button(w, "Anular")!.trigger("click");
    expect(sheet()?.textContent).toContain("deja de contar");
    await confirm(w);
    expect(api.voidMovement).toHaveBeenCalledWith(INVOICE_ID, "m1");
    expect(w.get("[data-testid=movement]").text()).toContain("Anulado el");
    expect(w.get("[data-testid=notice]").text()).toContain("Movimiento anulado.");
  });

  it("si anular no se permite, lo explica req('RN-F-10')", async () => {
    api.voidMovement.mockResolvedValue({ ok: false, status: 409, type: PROBLEM.voidNotAllowed });
    const w = await mountDetail(withSettlement({}, { movements: [movement()] }));
    await button(w, "Anular")!.trigger("click");
    await confirm(w);
    expect(w.text()).toContain("Anula antes la devolución.");
  });
});

describe("reclamar", () => {
  const overdue = () =>
    withSettlement({ overdue: "163.35", days_overdue: 5, next_due: "2026-12-12" });

  it("CA-FA-42: el texto del servidor se edita y solo sale al copiarlo req('RF-FA-14')", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      share: undefined,
      clipboard: { writeText: vi.fn() },
    });
    api.getClaim.mockResolvedValue({
      ok: true,
      data: {
        text: "Hola: quedan 163,35 €.",
        overdue: "163.35",
        due_date: "2026-12-12",
        has_iban: false,
      },
    });
    const w = await mountDetail(overdue());
    expect(button(w, "Apuntar cobro")).toBeDefined();
    await button(w, "Reclamar")!.trigger("click");
    await flushPromises();

    const text = w.get<HTMLTextAreaElement>("textarea");
    expect(text.element.value).toBe("Hola: quedan 163,35 €.");
    expect(w.get("[data-testid=no-iban]").text()).toContain("IBAN");
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    await text.setValue("Hola: ¿me pagas?");
    await confirm(w);

    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("Hola: ¿me pagas?");
    expect(w.text()).toContain("Mensaje copiado.");
  });

  it("con compartir, adjunta el PDF si se deja marcado req('RF-FA-14')", async () => {
    const share = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", {
      ...navigator,
      share,
      canShare: () => true,
      clipboard: { writeText: vi.fn() },
    });
    api.getClaim.mockResolvedValue({
      ok: true,
      data: { text: "Hola", overdue: "163.35", due_date: "2026-12-12", has_iban: true },
    });
    const w = await mountDetail(overdue());
    await button(w, "Reclamar")!.trigger("click");
    await flushPromises();
    expect(w.find("[data-testid=no-iban]").exists()).toBe(false);
    expect(w.get<HTMLInputElement>("input[type=checkbox]").element.checked).toBe(true);

    await confirm(w);

    const data = share.mock.calls[0]![0] as { text: string; files: File[] };
    expect(data.text).toBe("Hola");
    expect(data.files[0]!.name).toBe("F-2026-0007.pdf");
  });

  it("sin nada vencido no se ofrece reclamar req('RF-FA-14')", async () => {
    const w = await mountDetail(withSettlement({}));
    expect(button(w, "Reclamar")).toBeUndefined();
  });
});

describe("historial", () => {
  it("CA-FA-43: al abrirlo dice qué se hizo con el asistente y en qué rectificativa req('RF-FA-08')", async () => {
    api.getInvoiceHistory.mockResolvedValue({
      ok: true,
      data: {
        items: [
          {
            occurred_at: "2026-12-18T09:42:00Z",
            actor: "agent_confirmed",
            event_type: "payment_registered",
            invoice: null,
            phase: null,
            correction_type: null,
            method: "bizum",
          },
          {
            occurred_at: "2026-12-17T10:00:00Z",
            actor: "user",
            event_type: "corrective_issued",
            invoice: { id: OTHER_ID, number: "R-2026-0001" },
            phase: null,
            correction_type: "difference",
            method: null,
          },
        ],
      },
    });
    const w = await mountDetail(withSettlement({}));
    expect(api.getInvoiceHistory).not.toHaveBeenCalled();
    await button(w, "Historial")!.trigger("click");
    await flushPromises();

    expect(api.getInvoiceHistory).toHaveBeenCalledWith(INVOICE_ID);
    const lines = w.findAll("[data-testid=history] li").map((li) => li.text());
    expect(lines[0]).toMatch(/^18\/12\/2026, \d{2}:42 · Cobro apuntado con el asistente · Bizum$/);
    expect(lines[1]).toContain("Rectificativa emitida · R-2026-0001 · por diferencias");
    expect(lines[1]).not.toContain("asistente");
  });

  it("R8-F-13: abierto, se pone al día tras apuntar un cobro req('RF-FA-08')", async () => {
    api.getInvoiceHistory.mockResolvedValue({ ok: true, data: { items: [] } });
    api.registerMovement.mockResolvedValue({ ok: true, data: withSettlement({}) });
    const w = await mountDetail(withSettlement({}));
    await button(w, "Historial")!.trigger("click");
    await flushPromises();
    expect(api.getInvoiceHistory).toHaveBeenCalledTimes(1);

    await button(w, "Apuntar cobro")!.trigger("click");
    await w.get("input[type=radio][value=card]").setValue(true);
    await confirm(w);
    await flushPromises();
    expect(api.getInvoiceHistory).toHaveBeenCalledTimes(2);
  });
});
