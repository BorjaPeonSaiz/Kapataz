import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";

const api = vi.hoisted(() => ({ getExportSummary: vi.fn(), downloadExport: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));
const delivery = vi.hoisted(() => ({ download: vi.fn() }));
vi.mock("@/features/quotes/usePdfDelivery", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/quotes/usePdfDelivery")>()),
  ...delivery,
}));

import { online } from "@/lib/online";
import { previousQuarter, quarterOf, quarterRange, spainToday } from "@/lib/spainDate";
import type { ExportSummary } from "./api";
import ExportSheet from "./ExportSheet.vue";

let wrapper: VueWrapper | null = null;
const money = (s: string) => s.replace(/\s/g, " ");

function summary(over: Partial<ExportSummary> = {}): ExportSummary {
  return {
    start: "2026-10-01",
    end: "2026-12-31",
    count: 3,
    base: "1000.00",
    tax: "210.00",
    total: "1210.00",
    demo: true,
    ...over,
  };
}

async function mountSheet() {
  wrapper = mount(ExportSheet, { attachTo: document.body });
  await vi.advanceTimersByTimeAsync(400);
  return wrapper;
}
const confirmButton = (w: VueWrapper) => w.get("[data-testid=sheet-confirm]");

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  setActivePinia(createPinia());
  api.getExportSummary.mockResolvedValue({ ok: true, data: summary() });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("exportar el libro", () => {
  it("CA-FA-44: enseña cuántas facturas entran antes de descargar req('RF-FA-09')", async () => {
    api.downloadExport.mockResolvedValue({
      ok: true,
      data: { blob: new Blob(["x"]), filename: "facturas-2026-T4-DEMOSTRACION.xlsx" },
    });
    const w = await mountSheet();

    expect(api.getExportSummary).toHaveBeenCalledWith({});
    const shown = money(w.get("[data-testid=export-summary]").text());
    expect(shown).toContain("Entran 3 facturas, del 01/10/2026 al 31/12/2026.");
    expect(shown).toContain("Total 1210,00 €");
    expect(shown).toContain("demostración");
    expect(api.downloadExport).not.toHaveBeenCalled();

    await confirmButton(w).trigger("click");
    await vi.advanceTimersByTimeAsync(0);

    expect(api.downloadExport).toHaveBeenCalledWith({}, "xlsx");
    expect(delivery.download).toHaveBeenCalledWith(
      expect.any(Blob),
      "facturas-2026-T4-DEMOSTRACION.xlsx",
    );
  });

  it("el trimestre anterior y el CSV piden ese periodo y ese formato req('RF-FA-09')", async () => {
    api.downloadExport.mockResolvedValue({
      ok: true,
      data: { blob: new Blob(["x"]), filename: "f.csv" },
    });
    const w = await mountSheet();
    await w.get("input[type=radio][value=previous]").setValue(true);
    await w.get("input[type=radio][value=csv]").setValue(true);
    await vi.advanceTimersByTimeAsync(400);

    const wanted = quarterRange(previousQuarter(quarterOf(spainToday())));
    expect(api.getExportSummary).toHaveBeenLastCalledWith(wanted);
    await confirmButton(w).trigger("click");
    await vi.advanceTimersByTimeAsync(0);
    expect(api.downloadExport).toHaveBeenCalledWith(wanted, "csv");
  });

  it("sin facturas en el periodo no se descarga y dice por qué req('RF-FA-09')", async () => {
    api.getExportSummary.mockResolvedValue({ ok: true, data: summary({ count: 0 }) });
    const w = await mountSheet();
    expect(confirmButton(w).attributes("aria-disabled")).toBe("true");
    expect(w.text()).toContain("No hay facturas emitidas del 01/10/2026 al 31/12/2026.");
    await confirmButton(w).trigger("click");
    expect(api.downloadExport).not.toHaveBeenCalled();
  });

  it("entre dos fechas al revés no pregunta al servidor; con demasiadas, pide acortar req('RF-FA-09')", async () => {
    const w = await mountSheet();
    api.getExportSummary.mockClear();
    await w.get("input[type=radio][value=range]").setValue(true);
    const [start, end] = w.findAll("input[type=date]");
    await start!.setValue("2026-12-01");
    await end!.setValue("2026-11-01");
    await vi.advanceTimersByTimeAsync(400);
    expect(api.getExportSummary).not.toHaveBeenCalled();
    expect(w.text()).toContain("Pon las dos fechas, la primera antes que la segunda.");

    api.getExportSummary.mockResolvedValue({
      ok: false,
      status: 422,
      type: PROBLEM.tooManyDocuments,
    });
    await end!.setValue("2026-12-31");
    await vi.advanceTimersByTimeAsync(400);
    expect(api.getExportSummary).toHaveBeenCalledWith({ start: "2026-12-01", end: "2026-12-31" });
    expect(w.text()).toContain("Elige un periodo más corto.");
    expect(confirmButton(w).attributes("aria-disabled")).toBe("true");
  });

  it("si el recuento no llega, se puede volver a pedir req('RNF-08')", async () => {
    api.getExportSummary.mockResolvedValueOnce({ ok: false, status: 500 });
    const w = await mountSheet();
    expect(confirmButton(w).attributes("aria-disabled")).toBe("true");
    const retry = w.findAll("button").find((b) => b.text() === "Volver a intentarlo")!;
    await retry.trigger("click");
    await vi.advanceTimersByTimeAsync(400);
    expect(w.find("[role=alert]").exists()).toBe(false);
    expect(confirmButton(w).attributes("aria-disabled")).toBeUndefined();
  });

  it("sin red lo dice, y al volver pide el recuento solo req('RNF-08') req('RF-MO-03')", async () => {
    online.value = false;
    api.getExportSummary.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    const w = await mountSheet();
    expect(w.text()).toContain("Sin conexión");
    expect(api.getExportSummary).toHaveBeenCalledTimes(1);

    online.value = true;
    await vi.advanceTimersByTimeAsync(400);
    expect(api.getExportSummary).toHaveBeenCalledTimes(2);
    expect(w.text()).not.toContain("Sin conexión");
    expect(w.get("[data-testid=export-summary]").text()).toContain("Entran 3 facturas");
  });
});
