// Llamadas a /api/transcriptions (docs/09-diseno-voz.md §2). Cada fallo se traduce a un motivo
// de la SPA; el `detail` del servidor nunca se muestra (CA-VO-20).
import { api } from "@/api/client";
import { PROBLEM, problemType } from "@/api/problem";
import type { components } from "@/api/schema";

export type TranscriptionOut = components["schemas"]["TranscriptionOut"];

/** Por qué no hay texto. `assistant` lleva el estado al que pasa el chat (CA-VO-21). */
export type VoiceFailure =
  | { kind: "offline" }
  | { kind: "signedOut" }
  | { kind: "notUnderstood" }
  | { kind: "failed" }
  | { kind: "prepareFailed" }
  | { kind: "inProgress" }
  | { kind: "tooMany"; seconds: number }
  | { kind: "busy"; seconds: number }
  | { kind: "dailyLimit" }
  | { kind: "gone" }
  | { kind: "assistant"; block: "limit" | "subscription" | null; periodEnd: string | null };

export type VoiceResult<T> = { ok: true; data: T } | { ok: false; failure: VoiceFailure };

// Sin Retry-After, la ventana del límite por minuto.
const DEFAULT_WAIT_S = 60;
// Sin Retry-After, lo que pide el servidor con el audio en cola lleno (503 `voz-ocupada`).
const BUSY_WAIT_S = 30;

function retryAfter(response: Response, fallback: number): number {
  const wait = Number(response.headers.get("Retry-After"));
  return wait > 0 ? Math.ceil(wait) : fallback;
}

function assistantFailure(problem: unknown): VoiceFailure {
  const p = (typeof problem === "object" && problem !== null ? problem : {}) as {
    reason?: unknown;
    period_end?: unknown;
  };
  const periodEnd = typeof p.period_end === "string" ? p.period_end : null;
  if (p.reason === "limit_reached") return { kind: "assistant", block: "limit", periodEnd };
  if (p.reason === "subscription_inactive") {
    return { kind: "assistant", block: "subscription", periodEnd: null };
  }
  return { kind: "assistant", block: null, periodEnd: null };
}

export function failureOf(response: Response, problem: unknown): VoiceFailure {
  const type = problemType(problem);
  switch (response.status) {
    case 401:
      return { kind: "signedOut" };
    case 403:
      return type === PROBLEM.subscriptionInactive
        ? { kind: "assistant", block: "subscription", periodEnd: null }
        : { kind: "failed" };
    case 404:
      return { kind: "gone" };
    case 409:
      if (type === PROBLEM.transcriptionInProgress) return { kind: "inProgress" };
      if (type === PROBLEM.assistantUnavailable) return assistantFailure(problem);
      return { kind: "failed" };
    // Solo un fallo de la propia SPA: el usuario no elige el formato (docs/09 §6).
    case 413:
    case 415:
    case 422:
      return { kind: "prepareFailed" };
    case 429: {
      if (type === PROBLEM.voiceDailyLimit) return { kind: "dailyLimit" };
      return { kind: "tooMany", seconds: retryAfter(response, DEFAULT_WAIT_S) };
    }
    // No queda sitio para más audio en cola, en todo el servidor (S9-02).
    case 503:
      return type === PROBLEM.voiceBusy
        ? { kind: "busy", seconds: retryAfter(response, BUSY_WAIT_S) }
        : { kind: "failed" };
    default:
      return { kind: "failed" };
  }
}

async function settle<T>(
  run: () => Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<VoiceResult<T>> {
  try {
    const { data, error, response } = await run();
    if (response.ok && data !== undefined) return { ok: true, data };
    return { ok: false, failure: failureOf(response, error) };
  } catch {
    return { ok: false, failure: { kind: "offline" } };
  }
}

/** Sube el WAV tal cual, como `audio/wav` (CA-VO-12). */
export function uploadAudio(wav: Blob): Promise<VoiceResult<TranscriptionOut>> {
  return settle(() =>
    api.POST("/api/transcriptions", {
      // El contrato declara el cuerpo como texto; va el Blob sin serializar.
      body: wav as unknown as string,
      bodySerializer: (body: unknown) => body as BodyInit,
      headers: { "Content-Type": "audio/wav" },
    }),
  );
}

export function fetchTranscription(id: string): Promise<VoiceResult<TranscriptionOut>> {
  return settle(() =>
    api.GET("/api/transcriptions/{transcription_id}", {
      params: { path: { transcription_id: id } },
    }),
  );
}

/** Cancela sin esperar respuesta útil: si ya no existe, no hay nada que hacer. */
export async function cancelTranscription(id: string): Promise<void> {
  try {
    await api.DELETE("/api/transcriptions/{transcription_id}", {
      params: { path: { transcription_id: id } },
    });
  } catch {
    // Sin red: el servidor la caduca a los 15 minutos y libera el hueco igualmente.
  }
}
