import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent } from "vue";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";

const api = vi.hoisted(() => ({ saveInvoiceDraft: vi.fn(), getInvoice: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import type { Invoice, InvoiceDraftBody } from "./api";
import { invoice, invoiceLine, invoiceTotals, issuedInvoice } from "./testing";
import { AUTOSAVE_MS, RETRY_MS, useInvoiceDraft } from "./useInvoiceDraft";

let wrapper: VueWrapper | null = null;

function setup(initial: Invoice = invoice()) {
  let draft!: ReturnType<typeof useInvoiceDraft>;
  wrapper = mount(
    defineComponent({
      setup() {
        draft = useInvoiceDraft(initial);
        return () => null;
      },
    }),
  );
  return draft;
}

const ok = (data: Invoice): ApiResult<Invoice> => ({ ok: true, data });
const offline = { ok: false, status: 0, offline: true };
const bodies = () => api.saveInvoiceDraft.mock.calls.map((c) => c[1] as InvoiceDraftBody);
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);

/** Servidor falso: importes propios, nunca cantidad × precio (RN-02). */
const echo = (body: InvoiceDraftBody) =>
  invoice({
    lock_version: body.lock_version + 1,
    description: body.description ?? null,
    lines: (body.lines ?? []).map((l, i) =>
      invoiceLine({ position: i + 1, description: l.description, amount: "999.00" }),
    ),
    totals: invoiceTotals({ total: "1208.79" }),
  });

beforeEach(() => {
  setActivePinia(createPinia());
  vi.useFakeTimers();
  vi.clearAllMocks();
  api.saveInvoiceDraft.mockImplementation(async (_id: string, body: InvoiceDraftBody) =>
    ok(echo(body)),
  );
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
});

describe("useInvoiceDraft", () => {
  it("guarda a los 800 ms, vuelca los importes del servidor y anuncia el total una vez req('RF-FA-01') req('RN-02')", async () => {
    const d = setup();
    d.form.description = "Cuadro nuevo";
    expect(d.saveState.value).toBe("unsaved");
    expect(d.stale.value).toBe(true);
    await wait(AUTOSAVE_MS - 1);
    expect(api.saveInvoiceDraft).not.toHaveBeenCalled();
    await wait(1);
    expect(bodies()[0]).toMatchObject({ description: "Cuadro nuevo", lock_version: 1 });
    expect(d.form.lines[0]!.amount).toBe("999.00");
    expect(d.saveState.value).toBe("saved");
    expect(d.statusText.value).toBe("Guardado");
    expect(d.dirty.value).toBe(false);
    expect(d.announcement.value.replace(/\s/g, " ")).toBe("Total 1208,79 €");

    d.announcement.value = "";
    d.form.description = "Otro";
    await wait(AUTOSAVE_MS);
    expect(d.announcement.value).toBe("");
  });

  it("lo escrito durante un guardado se guarda enseguida, con la versión nueva req('RF-FA-01')", async () => {
    let answer!: () => void;
    api.saveInvoiceDraft.mockImplementationOnce(
      (_id: string, body: InvoiceDraftBody) =>
        new Promise((resolve) => (answer = () => resolve(ok(echo(body))))),
    );
    const d = setup();
    d.form.description = "Uno";
    d.commit();
    await wait(0);
    d.form.description = "Dos";
    answer();
    await wait(0);
    expect(bodies().map((b) => [b.description, b.lock_version])).toEqual([
      ["Uno", 1],
      ["Dos", 2],
    ]);
    expect(d.saveState.value).toBe("saved");
  });

  it("con un error no guarda y solo lo enseña al salir del campo o al guardar req('RF-FA-01')", async () => {
    const d = setup();
    const { key } = d.form.lines[0]!;
    d.form.lines[0]!.unitPrice = "";
    expect(d.lineError(key, "unitPrice")).toBe("");
    d.touch(key, "unitPrice");
    expect(d.lineError(key, "unitPrice")).not.toBe("");
    d.form.withholding = "200";
    expect(d.scalarError("withholding")).toBe("");
    expect(await d.saveNow()).toBe(false);
    expect(d.scalarError("withholding")).not.toBe("");
    expect(d.saveState.value).toBe("invalid");
    expect(await d.flush()).toBe(false);
    expect(api.saveInvoiceDraft).not.toHaveBeenCalled();
  });

  it("sin conexión reintenta solo, cada vez más tarde, y al volver la red req('RNF-08')", async () => {
    api.saveInvoiceDraft.mockResolvedValueOnce(offline).mockResolvedValueOnce(offline);
    const d = setup();
    d.form.description = "Sin red";
    await wait(AUTOSAVE_MS);
    expect(d.saveState.value).toBe("offline");
    expect(d.announcement.value).not.toBe("");
    await wait(RETRY_MS[0]);
    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(2);
    await wait(RETRY_MS[0]);
    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(2);
    window.dispatchEvent(new Event("online"));
    await wait(0);
    expect(d.saveState.value).toBe("saved");
  });

  it("un 409 deja el borrador en solo lectura y «Cargar lo último» lo devuelve req('RF-FA-01')", async () => {
    api.saveInvoiceDraft.mockResolvedValueOnce({
      ok: false,
      status: 409,
      type: PROBLEM.invoiceModified,
    });
    const d = setup();
    d.form.description = "Mío";
    await d.saveNow();
    expect(d.conflict.value).toBe("modified");
    expect(d.readonly.value).toBe(true);
    d.form.description = "Más";
    await wait(AUTOSAVE_MS);
    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(1);

    api.getInvoice.mockResolvedValueOnce({ ok: false, status: 500 });
    expect(await d.reload()).toBeNull();
    expect(d.saveErrorKey.value).not.toBe("");
    api.getInvoice.mockResolvedValueOnce(ok(invoice({ description: "Suyo", lock_version: 7 })));
    await d.reload();
    expect(d.conflict.value).toBeNull();
    expect(d.form.description).toBe("Suyo");
    expect(d.saveState.value).toBe("saved");
    expect(d.dirty.value).toBe(false);
  });

  it("si ya se emitió en otro sitio, lo dice y no se recarga como borrador req('RF-FA-02')", async () => {
    api.saveInvoiceDraft.mockResolvedValueOnce({
      ok: false,
      status: 409,
      type: PROBLEM.invoiceIssuedImmutable,
    });
    const d = setup();
    d.form.description = "Tarde";
    await d.saveNow();
    expect(d.conflict.value).toBe("issued");
    api.getInvoice.mockResolvedValueOnce(ok(issuedInvoice()));
    expect((await d.reload())?.status).toBe("issued");
    expect(d.conflict.value).toBe("issued");
    expect(d.form.description).toBe("Tarde");
  });

  it("quitar una línea se guarda enseguida y «Deshacer» la devuelve a su sitio req('RF-FA-01')", async () => {
    const d = setup(
      invoice({
        lines: [invoiceLine(), invoiceLine({ position: 2, description: "Enchufe" })],
      }),
    );
    const [first, second] = d.form.lines.map((l) => l.key) as [string, string];
    expect(d.removeLine(first)).toEqual({ next: second });
    expect(d.removed.value?.line.description).toBe("Punto de luz");
    await wait(0);
    expect(bodies()[0]!.lines).toHaveLength(1);
    d.undoRemove();
    expect(d.removed.value).toBeNull();
    expect(d.form.lines.map((l) => l.key)).toEqual([first, second]);
    await wait(0);
    expect(bodies()[1]!.lines).toHaveLength(2);

    d.removeLine(second);
    d.form.description = "Otra edición";
    expect(d.removed.value).toBeNull();
    expect(d.removeLine("no-existe")).toEqual({ next: null });
  });

  it("mover una línea cambia el orden y no se sale de la lista req('RF-FA-01')", async () => {
    const d = setup(
      invoice({ lines: [invoiceLine(), invoiceLine({ position: 2, description: "Enchufe" })] }),
    );
    const [first, second] = d.form.lines.map((l) => l.key) as [string, string];
    d.moveLine(first, -1);
    expect(d.dirty.value).toBe(false);
    d.moveLine(first, 1);
    expect(d.form.lines.map((l) => l.key)).toEqual([second, first]);
  });

  it("«resave» guarda aunque no haya cambios req('RN-F-12')", async () => {
    const d = setup();
    expect(await d.flush()).toBe(true);
    expect(api.saveInvoiceDraft).not.toHaveBeenCalled();
    expect(await d.resave()).toBe(true);
    expect(api.saveInvoiceDraft).toHaveBeenCalledTimes(1);
  });
});
