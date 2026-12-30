import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({
  getIssueSummary: vi.fn(),
  issueInvoice: vi.fn(),
  getInvoice: vi.fn(),
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

const suggestInstall = vi.hoisted(() => vi.fn());
vi.mock("@/features/pwa/install", () => ({ suggestInstall }));

import { online } from "@/lib/online";
import IssueSheet from "./IssueSheet.vue";
import { INVOICE_ID, invoice, issuedInvoice, issueSummary } from "./testing";
import { useIssue, type IssueOutcome } from "./useIssue";

let wrapper: VueWrapper | null = null;
let flow!: ReturnType<typeof useIssue>;
const outcomes: IssueOutcome[] = [];
const money = (s: string) => s.replace(/\s/g, " ");

/** La hoja tal como la usa el editor: abierta mientras la fase es `sheet` o `issuing`. */
const Host = defineComponent({
  setup() {
    flow = useIssue(() => INVOICE_ID);
    const confirm = async () => outcomes.push(await flow.confirm());
    return () =>
      (flow.phase.value === "sheet" || flow.phase.value === "issuing") && flow.summary.value
        ? h(IssueSheet, {
            summary: flow.summary.value,
            changed: flow.changed.value,
            error: flow.error.value,
            loading: flow.phase.value === "issuing",
            accepted: flow.accepted.value,
            "onUpdate:accepted": (v: boolean) => (flow.accepted.value = v),
            onConfirm: confirm,
            onCancel: () => flow.cancel(),
          })
        : h("p", { "data-testid": "phase" }, flow.phase.value);
  },
});

async function open() {
  wrapper = mount(Host, { attachTo: document.body });
  await flow.review();
  await flushPromises();
  return wrapper;
}
const confirmButton = (w: VueWrapper) => w.get("[data-testid=sheet-confirm]");

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  outcomes.length = 0;
  api.getIssueSummary.mockResolvedValue({ ok: true, data: issueSummary() });
  api.issueInvoice.mockResolvedValue({ ok: true, data: issuedInvoice() });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  document.body.innerHTML = "";
});

describe("emitir una factura", () => {
  it("CA-FA-20: si falta un dato no se abre la hoja, se ve la lista req('RF-FA-01')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({ missing: ["issuer_tax_id", "recipient_address"] }),
    });
    const w = await open();
    expect(flow.phase.value).toBe("missing");
    expect(w.find("[role=dialog]").exists()).toBe(false);
  });

  it("CA-FA-20: una serie que choca con el histórico tampoco abre la hoja req('RF-FA-02')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({ series_clash: { example: "F-2026-0003", proposed_series: "FA" } }),
    });
    await open();
    expect(flow.phase.value).toBe("missing");
  });

  it("CA-FA-21: la hoja tiene el foco en «Volver», repite el número y no se confirma con Intro desde un campo req('RF-FA-02') req('RNF-10')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({ pending_excess: { pending: "100.00", excess: "63.35" } }),
    });
    const w = await open();
    const dialog = w.get("[role=dialog]");
    expect(dialog.get("h2").classes()).toContain("bg-issued");
    expect(document.activeElement?.textContent?.trim()).toBe("Volver");
    expect(confirmButton(w).text()).toContain("Emitir factura F-2026-0007");
    expect(confirmButton(w).find("[data-testid=fiscal-lock]").exists()).toBe(true);

    const box = w.get("[data-testid=accept-excess]");
    const enter = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    box.element.dispatchEvent(enter);
    expect(enter.defaultPrevented).toBe(true);
    expect(api.issueInvoice).not.toHaveBeenCalled();
  });

  it("la hoja enseña lo que da el servidor, con retención y garantía restadas req('RF-FA-05') req('RF-FA-15')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({
        totals: {
          ...issueSummary().totals,
          withholding: "20.25",
          guarantee: "6.75",
          amount_due: "136.35",
        },
      }),
    });
    const w = await open();
    const row = (key: string) => money(w.get(`[data-row=${key}]`).text());
    expect(row("total")).toBe("163,35 €");
    expect(row("withholding")).toContain("menos");
    expect(row("withholding")).toContain("20,25 €");
    expect(row("guarantee")).toContain("6,75 €");
    expect(row("due")).toBe("136,35 €");
  });

  it("R8-F-04: en una rectificativa por diferencias, la retención y la garantía negativas también salen req('RF-FA-04') req('RF-FA-05') req('RF-FA-15')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({
        totals: {
          ...issueSummary().totals,
          base: "-100.00",
          tax: "-21.00",
          total: "-121.00",
          withholding: "-15.00",
          guarantee: "-5.00",
          amount_due: "-101.00",
        },
      }),
    });
    const w = await open();
    const row = (key: string) => w.get(`[data-row=${key}]`);
    const shown = (key: string) => money(row(key).get("[aria-hidden=true]").text());
    const read = (key: string) => money(row(key).get(".sr-only").text());
    // Se restaban; aquí se suman, sin «−-15,00 €».
    expect(money(row("withholding").text())).toBe("15,00 €");
    expect(money(row("guarantee").text())).toBe("5,00 €");
    expect(shown("total")).toBe("−121,00 €");
    expect(read("total")).toBe("menos 121,00 €");
    expect(read("due")).toBe("menos 101,00 €");
    expect(w.get("[data-testid=issue-summary]").text()).not.toContain("-");
  });

  it("R8-F-07: el número del botón de emitir no se parte por el guion req('RF-FA-02')", async () => {
    const w = await open();
    const number = w.get("[data-testid=sheet-confirm] [data-testid=issue-number]");
    expect(number.text()).toBe(issueSummary().number);
    expect(number.classes()).toContain("inline-block");
    expect(confirmButton(w).text()).toBe(`Emitir factura ${issueSummary().number}`);
  });

  it("CA-FA-22: con exceso sobre lo pendiente no se puede emitir sin marcar la casilla req('RF-FA-11')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({ pending_excess: { pending: "100.00", excess: "63.35" } }),
    });
    const w = await open();
    expect(confirmButton(w).attributes("aria-disabled")).toBe("true");
    expect(confirmButton(w).attributes("aria-describedby")).toBe("sheet-disabled-reason");
    expect(w.get("#sheet-disabled-reason").text()).toContain("Marca la casilla");
    expect(await flow.confirm()).toBeNull();
    expect(api.issueInvoice).not.toHaveBeenCalled();

    await w.get("[data-testid=accept-excess]").setValue(true);
    expect(confirmButton(w).attributes("aria-disabled")).toBeUndefined();
    await confirmButton(w).trigger("click");
    await flushPromises();
    expect(api.issueInvoice.mock.calls[0]![1]).toEqual({
      lock_version: 1,
      number: "F-2026-0007",
      issue_date: "2026-12-17",
      due_date: "2027-01-16",
      issuer: { name: "Electricidad Pérez", tax_id: "12345678Z", address: "C/ Uno 1" },
      recipient: { name: "Comunidad Calle Mayor 3", tax_id: "H12345678", address: "C/ Mayor 3" },
      accepted_excess: "63.35",
    });
  });

  it("CA-FA-23: si cambia el número no se emite; la hoja enseña el nuevo, desmarca y lleva el foco al aviso req('RF-FA-02')", async () => {
    api.getIssueSummary.mockResolvedValue({
      ok: true,
      data: issueSummary({ pending_excess: { pending: "100.00", excess: "63.35" } }),
    });
    api.issueInvoice.mockResolvedValue({
      ok: false,
      status: 409,
      type: PROBLEM.issueSummaryOutdated,
      summary: issueSummary({
        number: "F-2026-0008",
        pending_excess: { pending: "100.00", excess: "63.35" },
      }),
    });
    const w = await open();
    await w.get("[data-testid=accept-excess]").setValue(true);
    await confirmButton(w).trigger("click");
    await flushPromises();

    expect(outcomes).toEqual([null]);
    const notice = w.get("[data-testid=issue-changed]");
    expect(notice.attributes("role")).toBe("alert");
    expect(notice.text()).toContain("F-2026-0008");
    expect(document.activeElement).toBe(notice.element);
    expect(confirmButton(w).text()).toContain("F-2026-0008");
    expect((w.get("[data-testid=accept-excess]").element as HTMLInputElement).checked).toBe(false);
  });

  it("CA-FA-24: con la red caída a mitad se comprueba la factura antes de decir nada req('RNF-08')", async () => {
    api.issueInvoice.mockResolvedValue({ ok: false, status: 0, offline: true });
    api.getInvoice.mockResolvedValue({ ok: true, data: issuedInvoice() });
    const w = await open();
    await confirmButton(w).trigger("click");
    await flushPromises();
    expect(api.getInvoice).toHaveBeenCalledWith(INVOICE_ID);
    expect(outcomes[0]).toEqual({ issued: issuedInvoice() });
  });

  it("CA-FA-24: si tampoco se puede comprobar, no ofrece emitir otra vez hasta saberlo req('RNF-08')", async () => {
    api.issueInvoice.mockResolvedValue({ ok: false, status: 0, offline: true });
    api.getInvoice.mockResolvedValue({ ok: false, status: 0, offline: true });
    const w = await open();
    await confirmButton(w).trigger("click");
    await flushPromises();
    expect(flow.phase.value).toBe("unknown");
    expect(w.find("[role=dialog]").exists()).toBe(false);
    expect(await flow.confirm()).toBeNull();
    expect(api.issueInvoice).toHaveBeenCalledTimes(1);

    // Vuelve la red y sigue siendo un borrador: se revisa otra vez, sin emitir.
    api.getInvoice.mockResolvedValue({ ok: true, data: invoice() });
    await flow.check();
    expect(flow.phase.value).toBe("sheet");
    expect(api.issueInvoice).toHaveBeenCalledTimes(1);
  });

  it("sin conexión no se emite; emitida, ofrece instalar la app req('RF-MO-03') req('RF-MO-01')", async () => {
    const w = await open();
    online.value = false;
    await flushPromises();
    await confirmButton(w).trigger("click");
    online.value = true;
    await flushPromises();
    expect(api.issueInvoice).not.toHaveBeenCalled();
    expect(suggestInstall).not.toHaveBeenCalled();
    await confirmButton(w).trigger("click");
    await flushPromises();
    expect(api.issueInvoice).toHaveBeenCalledTimes(1);
    expect(suggestInstall).toHaveBeenCalledTimes(1);
  });

  it("CA-FA-25: un doble toque emite una sola factura req('RF-FA-02')", async () => {
    let release!: (v: unknown) => void;
    api.issueInvoice.mockImplementation(() => new Promise((r) => (release = r)));
    const w = await open();
    const button = confirmButton(w);
    await button.trigger("click");
    await button.trigger("click");
    await flow.confirm();
    expect(button.text()).toContain("Emitiendo");
    release({ ok: true, data: issuedInvoice() });
    await flushPromises();
    expect(api.issueInvoice).toHaveBeenCalledTimes(1);
  });

  it("un error del servidor deja la hoja abierta con el motivo, sin gastar número req('RF-FA-02')", async () => {
    api.issueInvoice.mockResolvedValue({ ok: false, status: 500, type: PROBLEM.internal });
    const w = await open();
    await confirmButton(w).trigger("click");
    await flushPromises();
    expect(api.getInvoice).not.toHaveBeenCalled();
    expect(w.find("[role=dialog]").exists()).toBe(true);
    expect(w.text()).toContain("No se ha emitido nada ni se ha gastado ningún número");
  });

  it.each([
    ["ya emitida", { ok: false, status: 409, type: PROBLEM.invoiceIssuedImmutable }],
    ["una pasarela sin respuesta del servidor", { ok: false, status: 502 }],
  ])(
    "R8-F-01: %s se comprueba antes de decir que no se ha emitido req('RF-FA-02') req('RNF-08')",
    async (_, failure) => {
      api.issueInvoice.mockResolvedValue(failure);
      api.getInvoice.mockResolvedValue({ ok: true, data: issuedInvoice() });
      const w = await open();
      await confirmButton(w).trigger("click");
      await flushPromises();
      expect(api.getInvoice).toHaveBeenCalledWith(INVOICE_ID);
      expect(outcomes[0]).toEqual({ issued: issuedInvoice() });
      expect(w.text()).not.toContain("No se ha emitido nada");
    },
  );

  it("R8-F-05: con el espacio cambiado en otra pestaña, la hoja lo dice req('RF-FA-02')", async () => {
    api.issueInvoice.mockResolvedValue({ ok: false, status: 409, type: PROBLEM.spaceChanged });
    const w = await open();
    await confirmButton(w).trigger("click");
    await flushPromises();
    expect(w.find("[role=dialog]").exists()).toBe(true);
    expect(w.text()).toContain("Has entrado o salido de la demostración en otra pestaña");
  });

  it("una factura cambiada en otro sitio devuelve el conflicto al editor req('RF-FA-01')", async () => {
    api.issueInvoice.mockResolvedValue({ ok: false, status: 409, type: PROBLEM.invoiceModified });
    const w = await open();
    await confirmButton(w).trigger("click");
    await flushPromises();
    expect(outcomes).toEqual([{ conflict: true }]);
    expect(flow.phase.value).toBe("idle");
  });
});
