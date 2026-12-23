// Llamadas a /api/transcriptions (docs/09-diseno-voz.md §2). Cada fallo se traduce a un motivo
// de la SPA; el `detail` del servidor nunca se muestra (CA-VO-20).
import { api } from "@/api/client";
import { PROBLEM } from "@/api/problem";
import { settle, type ApiFailure } from "@/api/result";
import type { components } from "@/api/schema";

export type TranscriptionOut = components["schemas"]["TranscriptionOut"];
type AssistantUnavailable = components["schemas"]["AssistantUnavailableProblem"];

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

function wait(f: ApiFailure, fallback: number): number {
  return f.retryAfter ? Math.ceil(f.retryAfter) : fallback;
}

/** Lee del 409 `asistente-no-disponible` lo que necesita el chat; lo que no encaje, se descarta. */
function assistantFailure(problem: unknown): VoiceFailure {
  const p = (typeof problem === "object" && problem !== null ? problem : {}) as Partial<
    Record<keyof AssistantUnavailable, unknown>
  >;
  const reason = p.reason as AssistantUnavailable["reason"] | undefined;
  switch (reason) {
    case "limit_reached":
      return {
        kind: "assistant",
        block: "limit",
        periodEnd: typeof p.period_end === "string" ? p.period_end : null,
      };
    case "subscription_inactive":
      return { kind: "assistant", block: "subscription", periodEnd: null };
    default:
      return { kind: "assistant", block: null, periodEnd: null };
  }
}

/** Traduce un fallo de la API (`f`, con el cuerpo del problema en `problem`) a su motivo. */
export function failureOf(f: ApiFailure, problem: unknown): VoiceFailure {
  if (f.offline) return { kind: "offline" };
  switch (f.status) {
    case 401:
      return { kind: "signedOut" };
    case 403:
      return f.type === PROBLEM.subscriptionInactive
        ? { kind: "assistant", block: "subscription", periodEnd: null }
        : { kind: "failed" };
    case 404:
      return { kind: "gone" };
    case 409:
      if (f.type === PROBLEM.transcriptionInProgress) return { kind: "inProgress" };
      if (f.type === PROBLEM.assistantUnavailable) return assistantFailure(problem);
      return { kind: "failed" };
    // Solo un fallo de la propia SPA: el usuario no elige el formato (docs/09 §6).
    case 413:
    case 415:
    case 422:
      return { kind: "prepareFailed" };
    case 429:
      if (f.type === PROBLEM.voiceDailyLimit) return { kind: "dailyLimit" };
      return { kind: "tooMany", seconds: wait(f, DEFAULT_WAIT_S) };
    // No queda sitio para más audio en cola, en todo el servidor (S9-02).
    case 503:
      return f.type === PROBLEM.voiceBusy
        ? { kind: "busy", seconds: wait(f, BUSY_WAIT_S) }
        : { kind: "failed" };
    default:
      return { kind: "failed" };
  }
}

// Como `call` de api/result.ts, pero el 409 del asistente necesita el cuerpo del problema.
async function request<T>(
  run: () => Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<VoiceResult<T>> {
  try {
    const r = await run();
    const result = settle(r);
    return result.ok ? result : { ok: false, failure: failureOf(result, r.error) };
  } catch {
    return { ok: false, failure: { kind: "offline" } };
  }
}

/** Sube el WAV tal cual, como `audio/wav` (CA-VO-12). */
export function uploadAudio(wav: Blob): Promise<VoiceResult<TranscriptionOut>> {
  return request(() =>
    api.POST("/api/transcriptions", {
      // El contrato declara el cuerpo como texto; va el Blob sin serializar.
      body: wav as unknown as string,
      bodySerializer: (body: unknown) => body as BodyInit,
      headers: { "Content-Type": "audio/wav" },
    }),
  );
}

export function fetchTranscription(id: string): Promise<VoiceResult<TranscriptionOut>> {
  return request(() =>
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
