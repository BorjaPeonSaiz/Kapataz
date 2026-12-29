import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { PROBLEM } from "@/api/problem";
import {
  approveDocument,
  deleteDocument,
  getDocumentFile,
  listDocuments,
  parsePendingReasons,
  uploadDocuments,
  uploadPhotos,
} from "./api";

const json = (body: unknown, status = 200, type = "application/json") =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": type } });

function lastRequest(): Request {
  return fetchMock.mock.calls.at(-1)![0] as Request;
}

const ID = "11111111-1111-4111-8111-111111111111";
const reason = {
  code: "total_no_cuadra",
  severity: "needs_acknowledgment",
  detail: "El total no cuadra.",
  field: "total",
  printed: "121.00",
  expected: "120.00",
  difference: "1.00",
};

describe("cliente de documentos", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    document.cookie = "kapataz_csrf=token";
  });
  afterEach(() => vi.unstubAllGlobals());

  it("el listado repite el parámetro status y envía el cursor req('RF-IN-06')", async () => {
    fetchMock.mockResolvedValue(json({ items: [], next_cursor: null }));
    const r = await listDocuments({ status: ["needs_review", "ready"], cursor: "abc" });
    expect(r.ok).toBe(true);
    const url = new URL(lastRequest().url);
    expect(url.searchParams.getAll("status")).toEqual(["needs_review", "ready"]);
    expect(url.searchParams.get("cursor")).toBe("abc");
  });

  it("borrar da el 204 por bueno y conserva el motivo de un rechazo req('RN-08')", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    expect(await deleteDocument(ID)).toEqual({ ok: true, data: null });
    expect(lastRequest().method).toBe("DELETE");
    expect(new URL(lastRequest().url).pathname).toBe(`/api/documents/${ID}`);

    fetchMock.mockResolvedValueOnce(
      json({ type: PROBLEM.documentStateChange }, 409, "application/problem+json"),
    );
    expect(await deleteDocument(ID)).toMatchObject({
      ok: false,
      status: 409,
      type: PROBLEM.documentStateChange,
    });
  });

  it("la subida es multipart con un campo files por PDF req('RF-IN-01')", async () => {
    fetchMock.mockResolvedValue(json({ items: [] }));
    // jsdom trae su propio FormData y File, que el Request de Node no acepta; en el navegador
    // son los mismos. Se usan los de Node (el FormData sale de Response.formData()).
    const NodeFormData = (await new Response(new URLSearchParams()).formData()).constructor;
    vi.stubGlobal("FormData", NodeFormData);
    const { File: NodeFile } = await import("node:buffer");
    const a = new NodeFile(["%PDF-1.7 a"], "a.pdf", { type: "application/pdf" }) as unknown as File;
    const b = new NodeFile(["%PDF-1.7 b"], "b.pdf", { type: "application/pdf" }) as unknown as File;
    const r = await uploadDocuments([a, b]);
    expect(r.ok).toBe(true);
    const req = lastRequest();
    expect(req.method).toBe("POST");
    expect(req.headers.get("content-type")).toMatch(/^multipart\/form-data; boundary=/);
    expect(req.headers.get("X-CSRF-Token")).toBe("token");
    const raw = await req.text();
    const names = [...raw.matchAll(/name="files"; filename="([^"]+)"/g)].map((m) => m[1]);
    expect(names).toEqual(["a.pdf", "b.pdf"]);
  });

  it("las fotos de un documento van en orden en el campo photos req('RF-IN-01')", async () => {
    fetchMock.mockResolvedValue(json({ items: [] }));
    const NodeFormData = (await new Response(new URLSearchParams()).formData()).constructor;
    vi.stubGlobal("FormData", NodeFormData);
    const { File: NodeFile } = await import("node:buffer");
    const photo = (name: string) =>
      new NodeFile(["x"], name, { type: "image/jpeg" }) as unknown as File;
    expect((await uploadPhotos([photo("primera.jpg"), photo("segunda.jpg")])).ok).toBe(true);
    const req = lastRequest();
    expect(new URL(req.url).pathname).toBe("/api/documents/photos");
    const raw = await req.text();
    const names = [...raw.matchAll(/name="photos"; filename="([^"]+)"/g)].map((m) => m[1]);
    expect(names).toEqual(["primera.jpg", "segunda.jpg"]);
  });

  it("no sube menos de 1 ni más de 10 PDF y no llama a la red req('RF-IN-01')", async () => {
    const file = new File(["x"], "a.pdf", { type: "application/pdf" });
    expect((await uploadDocuments([])).ok).toBe(false);
    const eleven = await uploadDocuments(Array.from({ length: 11 }, () => file));
    expect(eleven).toMatchObject({ ok: false, status: 422 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("el 409 aprobacion-bloqueada trae pendingReasons req('RF-IN-05')", async () => {
    fetchMock.mockResolvedValue(
      json(
        { type: PROBLEM.approvalBlocked, title: "x", status: 409, pending_reasons: [reason] },
        409,
        "application/problem+json",
      ),
    );
    const r = await approveDocument(ID);
    expect(r).toMatchObject({ ok: false, status: 409, type: PROBLEM.approvalBlocked });
    if (!r.ok)
      expect(r.pendingReasons).toEqual([
        { code: reason.code, severity: reason.severity, field: reason.field },
      ]);
  });

  it("el reintento de aprobar envía acknowledged y customer_id req('RF-IN-05') req('RF-IN-08')", async () => {
    fetchMock.mockResolvedValue(json({ id: "d", status: "approved" }));
    const customer = "22222222-2222-4222-8222-222222222222";
    const r = await approveDocument(ID, {
      acknowledged: ["total_no_cuadra"],
      customer_id: customer,
    });
    expect(r.ok).toBe(true);
    expect(await lastRequest().json()).toEqual({
      acknowledged: ["total_no_cuadra"],
      customer_id: customer,
    });
  });

  it("un 409 de otro tipo no inventa pendingReasons req('RF-IN-05')", async () => {
    fetchMock.mockResolvedValue(
      json({ type: "/problemas/otro", title: "x", status: 409 }, 409, "application/problem+json"),
    );
    const r = await approveDocument(ID);
    expect(r).toMatchObject({ ok: false, status: 409 });
    if (!r.ok) expect(r.pendingReasons).toBeUndefined();
  });

  it("el fichero llega como Blob con las credenciales de la sesión req('RF-IN-06')", async () => {
    fetchMock.mockResolvedValue(
      new Response("%PDF-1.7", { status: 200, headers: { "content-type": "application/pdf" } }),
    );
    const r = await getDocumentFile(ID);
    expect(r.ok).toBe(true);
    if (r.ok) expect(await r.data.text()).toBe("%PDF-1.7");
    expect(lastRequest().credentials).toBe("same-origin");
  });

  it("parsePendingReasons descarta lo que no encaja req('RF-IN-05')", () => {
    expect(parsePendingReasons(null)).toEqual([]);
    expect(parsePendingReasons({ pending_reasons: "x" })).toEqual([]);
    const out = parsePendingReasons({
      pending_reasons: [reason, { code: "x", severity: "otra" }, 3, { severity: "blocking" }],
    });
    expect(out).toEqual([{ code: reason.code, severity: reason.severity, field: reason.field }]);
  });
});
