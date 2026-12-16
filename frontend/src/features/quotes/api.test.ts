import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { PROBLEM } from "@/api/problem";
import { createCatalogItem, listCatalogItems } from "@/features/catalog/api";
import {
  duplicateQuote,
  getQuotePdf,
  getSendSummary,
  listQuotes,
  quoteAction,
  saveQuoteDraft,
} from "./api";
import { QUOTE_ID } from "./testing";

const json = (body: unknown, status = 200, type = "application/json") =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": type } });
const lastRequest = () => fetchMock.mock.calls.at(-1)![0] as Request;

describe("cliente de presupuestos", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    document.cookie = "kapataz_csrf=token";
  });
  afterEach(() => vi.unstubAllGlobals());

  it("el listado repite status, y envía q y el cursor req('RF-PR-01')", async () => {
    fetchMock.mockResolvedValue(json({ items: [], next_cursor: null, counts: {} }));

    await listQuotes({ status: ["partially_invoiced", "invoiced"], q: "ana", cursor: "abc" });

    const url = new URL(lastRequest().url);
    expect(url.searchParams.getAll("status")).toEqual(["partially_invoiced", "invoiced"]);
    expect(url.searchParams.get("q")).toBe("ana");
    expect(url.searchParams.get("cursor")).toBe("abc");
  });

  it("el PDF llega como blob y pide la versión que se ve req('RF-PR-06')", async () => {
    fetchMock.mockResolvedValue(
      new Response("%PDF-1.4", { status: 200, headers: { "content-type": "application/pdf" } }),
    );

    const r = await getQuotePdf(QUOTE_ID, 2);

    expect(new URL(lastRequest().url).pathname).toBe(`/api/quotes/${QUOTE_ID}/pdf`);
    expect(new URL(lastRequest().url).searchParams.get("version")).toBe("2");
    expect(r.ok && (await r.data.text())).toBe("%PDF-1.4");
  });

  it("si el PDF falla, se conserva el estado y sin red se dice req('RF-PR-06')", async () => {
    fetchMock.mockResolvedValue(json({ type: "x", status: 404 }, 404, "application/problem+json"));
    expect(await getQuotePdf(QUOTE_ID)).toMatchObject({ ok: false, status: 404 });
    fetchMock.mockRejectedValue(new TypeError("red"));
    expect(await getQuotePdf(QUOTE_ID)).toMatchObject({ ok: false, offline: true });
  });

  it("el resumen del envío es una lectura req('RF-PR-08')", async () => {
    fetchMock.mockResolvedValue(json({ number: "P-2026-0015" }));
    await getSendSummary(QUOTE_ID);
    expect(lastRequest().method).toBe("GET");
    expect(new URL(lastRequest().url).pathname).toBe(`/api/quotes/${QUOTE_ID}/send-summary`);
  });

  it("guardar el borrador es un PUT con el contenido y el lock_version req('RF-PR-02')", async () => {
    fetchMock.mockResolvedValue(json({ id: QUOTE_ID }));

    await saveQuoteDraft(QUOTE_ID, { validity_days: 30, lines: [], lock_version: 4 });

    const req = lastRequest();
    expect(req.method).toBe("PUT");
    expect(new URL(req.url).pathname).toBe(`/api/quotes/${QUOTE_ID}/draft`);
    expect(req.headers.get("X-CSRF-Token")).toBe("token");
    expect(await req.json()).toMatchObject({ lock_version: 4 });
  });

  it.each(["send", "revise", "accept", "reject", "discard-version"] as const)(
    "la acción %s manda el lock_version a su ruta req('RF-PR-04')",
    async (action) => {
      fetchMock.mockResolvedValue(json({ id: QUOTE_ID }));

      await quoteAction(QUOTE_ID, action, 7);

      const req = lastRequest();
      expect(new URL(req.url).pathname).toBe(`/api/quotes/${QUOTE_ID}/${action}`);
      expect(await req.json()).toEqual({ lock_version: 7 });
    },
  );

  it("duplicar sin cliente manda un cuerpo vacío y con cliente su id req('RF-PR-04')", async () => {
    fetchMock.mockResolvedValue(json({ id: QUOTE_ID }, 201));

    await duplicateQuote(QUOTE_ID);
    expect(await lastRequest().json()).toEqual({});

    await duplicateQuote(QUOTE_ID, "c-1");
    expect(await lastRequest().json()).toEqual({ customer_id: "c-1" });
  });

  it("el 422 faltan-datos-para-enviar trae la lista missing validada req('RF-PR-06')", async () => {
    fetchMock.mockResolvedValue(
      json(
        {
          type: PROBLEM.missingSendData,
          title: "Faltan datos",
          status: 422,
          missing: [
            { field: "line_price", line_id: "l-1" },
            { field: "recipient_type", line_id: null },
            { nope: true },
          ],
        },
        422,
        "application/problem+json",
      ),
    );

    const r = await quoteAction(QUOTE_ID, "send", 1);

    expect(r).toMatchObject({ ok: false, status: 422, type: PROBLEM.missingSendData });
    expect(!r.ok && r.missing).toEqual([
      { field: "line_price", line_id: "l-1" },
      { field: "recipient_type", line_id: null },
    ]);
  });

  it("un fallo de red es un resultado offline, no una excepción req('RNF-08')", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));

    const r = await listQuotes();

    expect(r).toMatchObject({ ok: false, status: 0, offline: true });
  });

  it("el catálogo pide archivados y búsqueda, y crea con POST req('RF-CF-02')", async () => {
    fetchMock.mockResolvedValue(json({ items: [] }));
    await listCatalogItems({ archived: true, q: "luz" });
    const url = new URL(lastRequest().url);
    expect(url.searchParams.get("archived")).toBe("true");
    expect(url.searchParams.get("q")).toBe("luz");

    fetchMock.mockResolvedValue(json({ id: "k" }, 201));
    await createCatalogItem({
      concept: "Luz",
      unit: "ud",
      reference_price: "45.00",
      is_material: false,
    });
    expect(lastRequest().method).toBe("POST");
  });
});
