import { formatMoney } from "@/lib/format";
import type { ReviewReason, ReviewReasonCode } from "./api";

type T = (key: string, params?: Record<string, unknown>) => string;
type Te = (key: string) => boolean;

/** Identidad de un motivo dentro de un documento (código y campo). */
export const reasonKey = (r: Pick<ReviewReason, "code" | "field">) => `${r.code}|${r.field ?? ""}`;

/**
 * Los avisos se aceptan por código: el servidor, al aprobar, recibe códigos y acepta todos los
 * avisos de ese código. Por eso hay una casilla por código y no por aviso.
 */
export const isAckable = (r: Pick<ReviewReason, "severity">) =>
  r.severity === "needs_acknowledgment";

/** Cuántos avisos aceptables hay de cada código. */
export function ackableCounts(reasons: ReviewReason[]): Map<ReviewReasonCode, number> {
  const out = new Map<ReviewReasonCode, number>();
  for (const r of reasons) if (isAckable(r)) out.set(r.code, (out.get(r.code) ?? 0) + 1);
  return out;
}

/** Avisos que quedan por resolver: los bloqueantes y los aceptables de códigos sin aceptar. */
export function remainingCount(
  reasons: ReviewReason[],
  acknowledged: Set<ReviewReasonCode>,
): number {
  return reasons.filter(
    (r) => r.severity === "blocking" || (isAckable(r) && !acknowledged.has(r.code)),
  ).length;
}

const ORDER = { blocking: 0, needs_acknowledgment: 1, informative: 2 } as const;

/** Bloqueantes primero, luego los que se pueden aceptar y al final los informativos. */
export function sortReasons(reasons: ReviewReason[]): ReviewReason[] {
  const rank = (r: ReviewReason) => (r.code === "contenido_sospechoso" ? -1 : ORDER[r.severity]);
  return [...reasons].sort((a, b) => rank(a) - rank(b));
}

/**
 * Texto del motivo por su código (con importes formateados en es-ES). `detail` del servidor solo
 * se usa si llega un código que esta versión no conoce.
 */
export function reasonText(t: T, te: Te, r: ReviewReason, labels?: FieldLabels): string {
  const base = `documents.reason.${r.code}`;
  const label = r.field ? labels?.get(r.field) : undefined;
  const key = LABELLED.has(r.code) && !label ? `${base}Generic` : base;
  if (!te(key)) return r.detail || t("documents.reason.unknown");
  return t(key, {
    printed: formatMoney(r.printed),
    expected: formatMoney(r.expected),
    difference: formatMoney(r.difference),
    field: label ?? "",
    Field: capitalize(label ?? ""),
  });
}

/** Etiquetas legibles de los campos de la extracción, por ruta (`customer.tax_id`). */
export type FieldLabels = ReadonlyMap<string, string>;

export function fieldLabels(fields: ReadonlyArray<{ path: string; label: string }>): FieldLabels {
  return new Map(fields.map((f) => [f.path, f.label]));
}

const capitalize = (s: string) => (s ? s.charAt(0).toLocaleUpperCase("es-ES") + s.slice(1) : s);

/** Códigos cuyo texto nombra el campo; sin etiqueta usan la variante `<código>Generic`. */
const LABELLED = new Set<string>([
  "falta_dato",
  "confianza_baja",
  "nif_no_valido",
  "linea_no_cuadra",
]);

/**
 * Motivo completo para un pendiente del 409: se busca en los `review_reasons` del detalle por
 * código y campo (el 409 no trae importes). Si no está, queda con los textos sin cifras.
 */
export function resolvePending(
  pending: Pick<ReviewReason, "code" | "severity" | "field">,
  known: ReviewReason[],
): { reason: ReviewReason; found: boolean } {
  const hit = known.find((k) => reasonKey(k) === reasonKey(pending));
  if (hit) return { reason: hit, found: true };
  return {
    reason: { ...pending, detail: "", printed: null, expected: null, difference: null },
    found: false,
  };
}
