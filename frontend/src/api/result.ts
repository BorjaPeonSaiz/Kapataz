// Resultado uniforme de una llamada a la API: éxito con datos o fallo con lo que la pantalla
// necesita (estado HTTP, `type` del problema, errores por campo y espera de un 429). Los tipos
// salen de schema.d.ts; aquí no se redeclara nada del contrato.
import type { components } from "./schema";
import { problemType } from "./problem";

type S = components["schemas"];

/** En qué punto está una pantalla con datos. */
export type ViewState = "loading" | "ready" | "notFound" | "error" | "offline";

/** Por qué una pantalla no tiene sus datos (`LoadState`). */
export const failedState = (failure: ApiFailure) => (failure.offline ? "offline" : "error");

/** Un dato que falta para enviar el presupuesto (422 `faltan-datos-para-enviar`). */
export type MissingItem = { field: string; line_id: string | null };

export type ApiFailure = {
  ok: false;
  /** 0 si la petición no llegó al servidor (sin red). */
  status: number;
  /** `type` del problema (RFC 9457), si lo hay. */
  type?: string;
  /** Errores por campo del 422. */
  errors?: S["FieldError"][];
  /** Solo en el 422 `faltan-datos-para-enviar`. */
  missing?: MissingItem[];
  /** Segundos de la cabecera `Retry-After` (429), si venía. */
  retryAfter?: number;
  /** La petición no llegó al servidor. */
  offline?: true;
};
export type ApiResult<T> = { ok: true; data: T } | ApiFailure;

/** Valida lo mínimo de `missing`; lo que no encaje se descarta (nunca se pinta texto del servidor). */
export function parseMissing(problem: unknown): MissingItem[] {
  if (typeof problem !== "object" || problem === null) return [];
  const raw = (problem as { missing?: unknown }).missing;
  if (!Array.isArray(raw)) return [];
  const out: MissingItem[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) continue;
    const r = item as Record<string, unknown>;
    if (typeof r.field !== "string") continue;
    out.push({ field: r.field, line_id: typeof r.line_id === "string" ? r.line_id : null });
  }
  return out;
}

export function failure(status: number, problem: unknown): ApiFailure {
  const f: ApiFailure = { ok: false, status, type: problemType(problem) };
  if (typeof problem === "object" && problem !== null) {
    const errors = (problem as { errors?: unknown }).errors;
    if (Array.isArray(errors)) f.errors = errors as S["FieldError"][];
    if ("missing" in problem) f.missing = parseMissing(problem);
  }
  return f;
}

export function settle<T>(r: { data?: T; error?: unknown; response: Response }): ApiResult<T> {
  if (r.response.ok && r.data !== undefined) return { ok: true, data: r.data };
  const f = failure(r.response.status, r.error);
  const wait = Number(r.response.headers.get("Retry-After"));
  if (Number.isFinite(wait) && wait > 0) f.retryAfter = wait;
  return f;
}

/** Ejecuta la llamada y convierte un fallo de red (fetch lanza) en un resultado `offline`. */
export async function call<T>(
  run: () => Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<ApiResult<T>> {
  try {
    return settle(await run());
  } catch {
    const f: ApiFailure = { ok: false, status: 0, offline: true };
    return f;
  }
}

/** Respuestas sin cuerpo: `call` espera datos, así que se da un `null` explícito. */
export function empty(run: () => Promise<{ error?: unknown; response: Response }>) {
  return call<null>(async () => {
    const { error, response } = await run();
    return response.ok ? { response, data: null } : { response, error };
  });
}
