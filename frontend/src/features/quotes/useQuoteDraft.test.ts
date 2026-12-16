import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent } from "vue";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import { useQuotesStore } from "@/stores/quotes";

const api = vi.hoisted(() => ({ saveQuoteDraft: vi.fn(), getQuote: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  ...api,
}));

import type { Quote, QuoteDraftBody } from "./api";
import { LINE_ID, line, quote, source, totals, version } from "./testing";
import { AUTOSAVE_MS, useQuoteDraft } from "./useQuoteDraft";

let wrapper: VueWrapper | null = null;

function setup(initial: Quote = quote()) {
  let draft!: ReturnType<typeof useQuoteDraft>;
  const Host = defineComponent({
    setup() {
      draft = useQuoteDraft(initial);
      return () => null;
    },
  });
  wrapper = mount(Host);
  return draft;
}

/** Servidor falso: devuelve ids, importes (que NO son cantidad × precio) y totales propios. */
function serverEcho(current: Quote, body: QuoteDraftBody): Quote {
  const lines = (body.lines ?? []).map((l, i) =>
    line({
      id: l.id ?? `new-${i}`,
      position: i + 1,
      description: l.description,
      quantity: l.quantity,
      unit: l.unit ?? null,
      unit_price: l.unit_price ?? null,
      amount: l.unit_price ? "999.00" : null,
      price_source: l.catalog_item_id ? source({ kind: "catalog" }) : source({ kind: "manual" }),
    }),
  );
  return quote({
    ...current,
    lock_version: body.lock_version + 1,
    current_version: version({
      ...current.current_version,
      lines,
      totals: totals({ base: "1000.00" }),
    }),
  });
}

const lastBody = () => api.saveQuoteDraft.mock.calls.at(-1)![1] as QuoteDraftBody;
const ok = (data: Quote): ApiResult<Quote> => ({ ok: true, data });
const fail = (over: Record<string, unknown>) => ({ ok: false, status: 409, ...over });

beforeEach(() => {
  setActivePinia(createPinia());
  vi.useFakeTimers();
  vi.clearAllMocks();
  api.saveQuoteDraft.mockImplementation(async (_id: string, body: QuoteDraftBody) =>
    ok(serverEcho(quote(), body)),
  );
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
});

describe("useQuoteDraft: autoguardado", () => {
  it("guarda a los 800 ms de dejar de escribir, no antes req('RF-PR-02')", async () => {
    const d = setup();

    d.form.subject = "Reforma";
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS - 1);
    expect(api.saveQuoteDraft).not.toHaveBeenCalled();
    expect(d.saveState.value).toBe("unsaved");

    await vi.advanceTimersByTimeAsync(1);

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
    expect(lastBody()).toMatchObject({ subject: "Reforma", lock_version: 1 });
    expect(d.saveState.value).toBe("saved");
    expect(d.statusText.value).toBe("Guardado");
  });

  it("cada tecla reinicia la espera: varias pulsaciones, un solo guardado req('RF-PR-02')", async () => {
    const d = setup();

    for (const text of ["R", "Re", "Ref"]) {
      d.form.subject = text;
      await vi.advanceTimersByTimeAsync(500);
    }
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
    expect(lastBody().subject).toBe("Ref");
  });

  it("salir de un campo (commit) guarda ya, sin esperar req('RF-PR-02')", async () => {
    const d = setup();

    d.form.recipientType = "private";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
    expect(lastBody().recipient_type).toBe("private");
  });

  it("mientras guarda dice «Guardando…» y atenúa los importes req('RN-02')", async () => {
    let release!: (r: ApiResult<Quote>) => void;
    api.saveQuoteDraft.mockImplementation(() => new Promise((r) => (release = r)));
    const d = setup();

    d.form.subject = "x";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.saveState.value).toBe("saving");
    expect(d.statusText.value).toBe("Guardando…");
    expect(d.calculating.value).toBe(true);

    release(ok(quote()));
    await vi.advanceTimersByTimeAsync(0);
    expect(d.calculating.value).toBe(false);
  });

  it("los importes y los totales son los del servidor, no cantidad × precio req('RN-02')", async () => {
    const d = setup();

    d.form.lines[0]!.quantity = "4";
    d.form.lines[0]!.unitPrice = "10";
    // Hasta que responde el servidor, el importe de la línea no se toca.
    expect(d.form.lines[0]!.amount).toBe("135.00");
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.form.lines[0]!.amount).toBe("999.00");
    expect(d.totals.value.base).toBe("1000.00");
  });

  it("el origen y la propuesta sustituida se vuelcan del servidor req('RN-06')", async () => {
    const replaced = { unit_price: "45.00", price_source: source({ kind: "catalog" }) };
    api.saveQuoteDraft.mockImplementation(async (_id: string, body: QuoteDraftBody) => {
      const echo = serverEcho(quote(), body);
      echo.current_version.lines[0] = {
        ...echo.current_version.lines[0]!,
        replaced_proposal: replaced,
      };
      return ok(echo);
    });
    const d = setup();

    d.form.lines[0]!.unitPrice = "50";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.form.lines[0]!.priceSource.kind).toBe("manual");
    expect(d.form.lines[0]!.replaced).toEqual(replaced);
  });

  it("sigue escribiendo mientras guarda: se guarda otra vez al terminar req('RF-PR-02')", async () => {
    let release!: (r: ApiResult<Quote>) => void;
    api.saveQuoteDraft
      .mockImplementationOnce(() => new Promise((r) => (release = r)))
      .mockImplementation(async (_id: string, body: QuoteDraftBody) =>
        ok(serverEcho(quote(), body)),
      );
    const d = setup();

    d.form.subject = "uno";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);
    d.form.subject = "dos";
    release(ok(quote({ lock_version: 2 })));
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(2);
    expect(lastBody().subject).toBe("dos");
    expect(lastBody().lock_version).toBe(2);
    expect(d.saveState.value).toBe("saved");
  });

  it("una línea nueva sin nada escrito no se envía; con contenido, sí, y recibe su id req('RF-PR-01')", async () => {
    const d = setup();
    const key = d.addLine();

    d.form.recipientType = "private";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);
    expect(lastBody().lines).toHaveLength(1);

    const added = d.form.lines.find((l) => l.key === key)!;
    added.description = "Enchufe";
    added.unitPrice = "12,5";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(lastBody().lines).toHaveLength(2);
    expect(lastBody().lines?.[1]).toMatchObject({ description: "Enchufe", unit_price: "12.5" });
    expect(added.id).toBe("new-1");
  });

  it("flush guarda lo pendiente y dice si ya no queda nada req('RF-PR-02')", async () => {
    const d = setup();

    d.form.subject = "pendiente";
    const done = await d.flush();

    expect(done).toBe(true);
    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
  });

  it("anuncia el total una sola vez, y solo si ha cambiado req('RF-PR-02')", async () => {
    const d = setup();

    d.form.subject = "a";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);
    expect(d.announcement.value.replace(/\s/g, " ")).toBe("Total sin IVA 1000,00 €");

    d.announcement.value = "";
    d.form.subject = "b";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.announcement.value).toBe("");
  });

  it("muestra la hora cuando el último guardado tiene más de un minuto req('RF-PR-02')", async () => {
    const d = setup();
    d.form.subject = "a";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);
    expect(d.statusText.value).toBe("Guardado");

    await vi.advanceTimersByTimeAsync(90_000);

    expect(d.statusText.value).toMatch(/^Guardado a las \d{2}:\d{2}$/);
  });
});

describe("useQuoteDraft: validación", () => {
  it("con datos no válidos no guarda y lo dice; el error sale al abandonar el campo req('RF-PR-01')", async () => {
    const d = setup();

    d.form.lines[0]!.quantity = "abc";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(api.saveQuoteDraft).not.toHaveBeenCalled();
    expect(d.saveState.value).toBe("invalid");
    const key = d.form.lines[0]!.key;
    expect(d.fieldError(key, "quantity")).toBe("");
    d.touch(key, "quantity");
    expect(d.fieldError(key, "quantity")).toBe("Escribe solo números. Por ejemplo: 12,50.");
  });

  it("«Guardar ahora» enseña todos los errores req('RF-PR-01')", async () => {
    const d = setup();
    d.form.lines[0]!.discount = "150";
    d.form.validityDays = "0";

    expect(await d.saveNow()).toBe(false);

    const key = d.form.lines[0]!.key;
    expect(d.fieldError(key, "discount")).toBe("El descuento va de 0 a 100 %.");
    expect(d.validityMessage()).toBe("Pon un número de días de 1 a 365.");
    expect(d.attempted.value).toBe(true);
  });

  it("al corregirlo vuelve a guardar req('RF-PR-01')", async () => {
    const d = setup();
    d.form.lines[0]!.quantity = "0";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);
    expect(d.saveState.value).toBe("invalid");

    d.form.lines[0]!.quantity = "2";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
    expect(d.saveState.value).toBe("saved");
  });
});

describe("useQuoteDraft: conflicto 409", () => {
  it("presupuesto-modificado: solo lectura, sin reintentos en bucle req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteModified }));
    const d = setup();

    d.form.subject = "mío";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.conflict.value).toBe("modified");
    expect(d.saveState.value).toBe("conflict");
    expect(d.readonly.value).toBe(true);

    d.form.subject = "otra";
    d.commit();
    await vi.advanceTimersByTimeAsync(5000);
    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(1);
  });

  it("«Cargar lo último» recarga y conserva lo escrito en «Lo que habías escrito» req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteModified }));
    const fresh = quote({
      lock_version: 9,
      current_version: version({
        subject: "Del otro sitio",
        lines: [line({ quantity: "5.0000" })],
      }),
    });
    api.getQuote.mockResolvedValue(ok(fresh));
    const d = setup();

    d.form.lines[0]!.quantity = "4";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);
    expect(await d.reload()).toBe(true);

    expect(d.conflict.value).toBeNull();
    expect(d.readonly.value).toBe(false);
    expect(d.form.subject).toBe("Del otro sitio");
    expect(d.form.lines[0]!.quantity).toBe("5");
    expect(d.lost.value).toEqual([{ field: "Cantidad de «Punto de luz»", value: "4" }]);
    expect(d.saveState.value).toBe("saved");
  });

  it("presupuesto-no-editable: ya está enviado, sin guardar req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteNotEditable }));
    const d = setup();

    d.form.subject = "x";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.conflict.value).toBe("locked");
    expect(d.readonly.value).toBe(true);
  });

  it("si recargar falla, el conflicto sigue y no se pierde nada req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValue(fail({ type: PROBLEM.quoteModified }));
    api.getQuote.mockResolvedValue({ ok: false, status: 0, offline: true });
    const d = setup();
    d.form.subject = "mío";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(await d.reload()).toBe(false);

    expect(d.conflict.value).toBe("modified");
    expect(d.form.subject).toBe("mío");
  });
});

describe("useQuoteDraft: sin conexión y errores", () => {
  it("sin red conserva lo escrito y avisa; al volver la red se guarda solo req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValueOnce({ ok: false, status: 0, offline: true });
    const d = setup();

    d.form.subject = "sin red";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.saveState.value).toBe("offline");
    expect(d.statusText.value).toBe("Sin guardar: no hay conexión. Se guardará al volver.");
    expect(d.form.subject).toBe("sin red");
    expect(d.dirty.value).toBe(true);
    expect(d.stale.value).toBe(true);
    expect(d.calculating.value).toBe(false);

    window.dispatchEvent(new Event("online"));
    await vi.advanceTimersByTimeAsync(0);

    expect(api.saveQuoteDraft).toHaveBeenCalledTimes(2);
    expect(d.saveState.value).toBe("saved");
    expect(d.dirty.value).toBe(false);
  });

  it("un error del servidor deja el mensaje por su código y se puede reintentar req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockResolvedValueOnce({
      ok: false,
      status: 422,
      type: PROBLEM.lineInvalid,
    });
    const d = setup();

    d.form.subject = "x";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(d.saveState.value).toBe("error");
    expect(d.saveErrorKey.value).toBe("errors.problem.lineInvalid");
    expect(d.form.subject).toBe("x");

    d.retry();
    await vi.advanceTimersByTimeAsync(0);
    expect(d.saveState.value).toBe("saved");
  });

  it("sin suscripción (403) marca solo lectura en el almacén req('RN-12')", async () => {
    api.saveQuoteDraft.mockResolvedValue({
      ok: false,
      status: 403,
      type: PROBLEM.subscriptionInactive,
    });
    const d = setup();

    d.form.subject = "x";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(useQuotesStore().readOnly).toBe(true);
    expect(d.saveState.value).toBe("error");
  });
});

describe("useQuoteDraft: líneas", () => {
  it("quitar y deshacer devuelve la línea a su sitio req('RF-PR-01')", async () => {
    const d = setup(
      quote({
        current_version: version({
          lines: [
            line({ id: "a", description: "A" }),
            line({ id: "b", description: "B" }),
            line({ id: "c", description: "C" }),
          ],
        }),
      }),
    );

    const { next } = d.removeLine(d.form.lines[1]!.key);

    expect(d.form.lines.map((l) => l.description)).toEqual(["A", "C"]);
    expect(next).toBe(d.form.lines[1]!.key);
    expect(d.removed.value?.line.description).toBe("B");

    d.undoRemove();

    expect(d.form.lines.map((l) => l.description)).toEqual(["A", "B", "C"]);
    expect(d.removed.value).toBeNull();
  });

  it("una edición posterior descarta el «Deshacer» req('RF-PR-01')", () => {
    const d = setup();
    d.removeLine(d.form.lines[0]!.key);
    expect(d.removed.value).not.toBeNull();

    d.form.subject = "otra cosa";

    expect(d.removed.value).toBeNull();
  });

  it("quitar la última línea no devuelve siguiente req('RF-PR-01')", () => {
    const d = setup();

    expect(d.removeLine(d.form.lines[0]!.key).next).toBeNull();
  });

  it("subir y bajar reordenan sin arrastrar, y respetan los extremos req('RF-PR-01')", async () => {
    const d = setup(
      quote({
        current_version: version({
          lines: [line({ id: "a", description: "A" }), line({ id: "b", description: "B" })],
        }),
      }),
    );
    const [a, b] = d.form.lines.map((l) => l.key) as [string, string];

    d.moveLine(b, -1);
    expect(d.form.lines.map((l) => l.description)).toEqual(["B", "A"]);
    d.moveLine(b, -1);
    expect(d.form.lines.map((l) => l.description)).toEqual(["B", "A"]);
    d.moveLine(a, 1);
    expect(d.form.lines.map((l) => l.description)).toEqual(["B", "A"]);
    await vi.advanceTimersByTimeAsync(0);

    expect(lastBody().lines?.map((l) => l.id)).toEqual(["b", "a"]);
  });

  it("elegir un concepto del catálogo rellena la línea como nueva y cita el concepto req('RF-CF-02')", async () => {
    const d = setup();
    const l = d.form.lines[0]!;

    d.applyCatalog(l.key, {
      id: "k-1",
      concept: "Enchufe",
      unit: "ud",
      reference_price: "12.50",
      is_material: true,
    });
    await vi.advanceTimersByTimeAsync(0);

    expect(l).toMatchObject({ description: "Enchufe", unitPrice: "12,50", isMaterial: true });
    expect(lastBody().lines?.[0]).toMatchObject({ catalog_item_id: "k-1", unit_price: "12.50" });
    expect(lastBody().lines?.[0]).not.toHaveProperty("id");
    // Una vez guardada, la línea ya tiene su id y no vuelve a citar el concepto.
    expect(l.id).toBe("new-0");
    expect(l.catalogItemId).toBeNull();
  });

  it("las líneas que ya existían viajan con su id req('RF-PR-01')", async () => {
    const d = setup();

    d.form.lines[0]!.quantity = "2";
    d.commit();
    await vi.advanceTimersByTimeAsync(0);

    expect(lastBody().lines?.[0]?.id).toBe(LINE_ID);
  });
});

describe("useQuoteDraft: precio propuesto por el servidor", () => {
  const median = source({ kind: "history_median", sample_count: 12, min: "38.00", max: "52.00" });
  /** Servidor falso que propone 45,00 € a quien lo pide. */
  const proposing = async (_id: string, body: QuoteDraftBody) => {
    const next = serverEcho(quote(), body);
    next.current_version.lines.forEach((l, i) => {
      if (body.lines?.[i]?.use_proposal)
        Object.assign(l, { unit_price: "45.00", price_source: median });
    });
    return ok(next);
  };
  function newLine(d: ReturnType<typeof setup>, description = "Punto de luz") {
    const key = d.addLine();
    const l = d.form.lines.find((x) => x.key === key)!;
    l.description = description;
    return l;
  }
  async function finish(d: ReturnType<typeof setup>, key: string) {
    d.requestProposal(key);
    d.commit();
    await vi.advanceTimersByTimeAsync(0);
  }

  it("el autoguardado a medio escribir no pide precio; terminar el concepto, sí req('RF-PR-02')", async () => {
    api.saveQuoteDraft.mockImplementation(proposing);
    const d = setup();
    const l = newLine(d, "Punto");

    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(lastBody().lines!.at(-1)).toMatchObject({ use_proposal: false });
    expect(l.unitPrice).toBe("");

    l.description = "Punto de luz";
    await finish(d, l.key);

    // La petición no lleva ninguna cifra: el precio lo pone el servidor (RN-02).
    expect(lastBody().lines!.at(-1)).toMatchObject({
      description: "Punto de luz",
      unit_price: null,
      use_proposal: true,
    });
    expect(l.unitPrice).toBe("45,00");
    expect(l.priceSource.kind).toBe("history_median");
    expect(d.saveState.value).toBe("saved");
  });

  it("un precio escrito no se sustituye, y uno borrado no vuelve solo req('RN-06')", async () => {
    api.saveQuoteDraft.mockImplementation(proposing);
    const d = setup();
    const l = newLine(d);
    l.unitPrice = "60";
    await finish(d, l.key);
    expect(lastBody().lines!.at(-1)).toMatchObject({ unit_price: "60" });
    expect(lastBody().lines!.at(-1)).toMatchObject({ use_proposal: false });

    const other = newLine(d, "Enchufe");
    await finish(d, other.key);
    expect(other.unitPrice).toBe("45,00");
    other.unitPrice = "";
    await finish(d, other.key);
    expect(lastBody().lines!.at(-1)).toMatchObject({ use_proposal: false });
    expect(other.unitPrice).toBe("");

    // Con otra unidad es otra pregunta.
    other.unit = "h";
    await finish(d, other.key);
    expect(lastBody().lines!.at(-1)).toMatchObject({ unit: "h", use_proposal: true });
  });

  it("si mientras llega se escribe un precio, gana el escrito req('RN-06')", async () => {
    let release!: () => void;
    api.saveQuoteDraft.mockImplementationOnce(async (id: string, body: QuoteDraftBody) => {
      await new Promise<void>((resolve) => (release = resolve));
      return proposing(id, body);
    });
    const d = setup();
    const l = newLine(d);
    await finish(d, l.key);
    l.unitPrice = "50";
    release();
    await vi.advanceTimersByTimeAsync(0);

    expect(l.unitPrice).toBe("50");
  });

  it("si falla el guardado, el reintento vuelve a pedir el precio req('RNF-10')", async () => {
    api.saveQuoteDraft.mockResolvedValueOnce(fail({ status: 0, offline: true }));
    const d = setup();
    const l = newLine(d);
    await finish(d, l.key);
    expect(d.saveState.value).toBe("offline");

    api.saveQuoteDraft.mockImplementation(proposing);
    d.retry();
    await vi.advanceTimersByTimeAsync(0);

    expect(lastBody().lines!.at(-1)).toMatchObject({ use_proposal: true });
    expect(l.unitPrice).toBe("45,00");
  });
});
