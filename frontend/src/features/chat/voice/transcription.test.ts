import { afterEach, describe, expect, it, vi } from "vitest";

// openapi-fetch toma globalThis.fetch al crear el cliente: se sustituye antes de importarlo.
const fetchMock = vi.hoisted(() => {
  const fn = vi.fn();
  globalThis.fetch = ((...args: unknown[]) => fn(...args)) as typeof fetch;
  return fn;
});

import { settle, type ApiFailure } from "@/api/result";
import { cancelTranscription, failureOf, fetchTranscription, uploadAudio } from "./transcription";

const ID = "f0f0f0f0-f0f0-4f0f-8f0f-f0f0f0f0f0f0";
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wav = () => new Blob([new Uint8Array(44)], { type: "audio/wav" });
/** El motivo de una respuesta con error, como lo calcula la llamada. */
const reasonOf = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  failureOf(
    settle({ response: new Response(null, { status, headers }), error: body }) as ApiFailure,
    body,
  );

describe("API de las transcripciones", () => {
  afterEach(() => {
    fetchMock.mockReset();
    document.cookie = "kapataz_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
  });

  it("CA-VO-12: sube el WAV tal cual como audio/wav req('RF-VO-02')", async () => {
    document.cookie = "kapataz_csrf=token";
    fetchMock.mockResolvedValueOnce(json({ id: ID, status: "queued" }, 202));
    const audio = wav();
    const result = await uploadAudio(audio);
    expect(result).toEqual({ ok: true, data: { id: ID, status: "queued" } });
    const request = fetchMock.mock.calls[0]![0] as Request;
    expect(request.method).toBe("POST");
    expect(new URL(request.url).pathname).toBe("/api/transcriptions");
    expect(request.headers.get("Content-Type")).toBe("audio/wav");
    expect((await request.arrayBuffer()).byteLength).toBe(audio.size);
  });

  it("consulta y cancela por id req('RF-VO-03')", async () => {
    document.cookie = "kapataz_csrf=token";
    fetchMock
      .mockResolvedValueOnce(json({ id: ID, status: "done", text: "hola" }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    expect(await fetchTranscription(ID)).toEqual({
      ok: true,
      data: { id: ID, status: "done", text: "hola" },
    });
    await cancelTranscription(ID);
    const [get, del] = fetchMock.mock.calls.map((c) => c[0] as Request);
    expect([get!.method, new URL(get!.url).pathname]).toEqual(["GET", `/api/transcriptions/${ID}`]);
    expect([del!.method, new URL(del!.url).pathname]).toEqual([
      "DELETE",
      `/api/transcriptions/${ID}`,
    ]);
  });

  it("sin red, la subida da `offline` y cancelar no lanza req('RF-VO-01')", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    expect(await uploadAudio(wav())).toEqual({ ok: false, failure: { kind: "offline" } });
    await expect(cancelTranscription(ID)).resolves.toBeUndefined();
  });

  it("CA-VO-20: cada código del servidor da su motivo, sin el detail req('RF-VO-01') req('RNF-11')", () => {
    const cases: Array<[number, string, Record<string, string>, unknown]> = [
      [415, "audio-no-admitido", {}, { kind: "prepareFailed" }],
      [413, "audio-demasiado-grande", {}, { kind: "prepareFailed" }],
      [422, "audio-demasiado-largo", {}, { kind: "prepareFailed" }],
      [422, "audio-demasiado-corto", {}, { kind: "prepareFailed" }],
      [409, "transcripcion-en-curso", {}, { kind: "inProgress" }],
      [429, "demasiadas-peticiones", { "Retry-After": "12" }, { kind: "tooMany", seconds: 12 }],
      [429, "demasiadas-peticiones", {}, { kind: "tooMany", seconds: 60 }],
      [429, "limite-de-voz-alcanzado", {}, { kind: "dailyLimit" }],
      [503, "voz-ocupada", { "Retry-After": "30" }, { kind: "busy", seconds: 30 }],
      [503, "voz-ocupada", {}, { kind: "busy", seconds: 30 }],
      [503, "consulta-sin-tiempo", {}, { kind: "failed" }],
      [404, "transcripcion-no-encontrada", {}, { kind: "gone" }],
      [401, "no-autenticado", {}, { kind: "signedOut" }],
      [
        403,
        "suscripcion-inactiva",
        {},
        { kind: "assistant", block: "subscription", periodEnd: null },
      ],
      [403, "csrf-no-valido", {}, { kind: "failed" }],
      [500, "error-interno", {}, { kind: "failed" }],
      [409, "otro-conflicto", {}, { kind: "failed" }],
    ];
    for (const [status, slug, headers, expected] of cases) {
      const body = { type: `/problemas/${slug}`, detail: "texto del servidor" };
      expect(reasonOf(status, body, headers), slug).toEqual(expected);
    }
  });

  it("CA-VO-21: asistente-no-disponible dice a qué estado pasa el chat req('RF-VO-01')", () => {
    const type = "/problemas/asistente-no-disponible";
    expect(
      reasonOf(409, { type, reason: "limit_reached", period_end: "2027-01-01T00:00:00Z" }),
    ).toEqual({ kind: "assistant", block: "limit", periodEnd: "2027-01-01T00:00:00Z" });
    expect(reasonOf(409, { type, reason: "subscription_inactive" })).toEqual({
      kind: "assistant",
      block: "subscription",
      periodEnd: null,
    });
    expect(reasonOf(409, { type, reason: "unavailable" })).toEqual({
      kind: "assistant",
      block: null,
      periodEnd: null,
    });
  });
});
