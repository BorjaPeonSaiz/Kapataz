// Estado de un presupuesto en pantalla (docs/07 §3.2): siempre icono más texto, nunca solo color.
import type { Quote, QuoteStatus, QuoteVersion } from "./api";

export type BadgeTone = "neutral" | "success" | "warning" | "draft";
export type BadgeIcon =
  "pencil" | "send" | "check" | "x" | "clock" | "half" | "double-check" | "layers";
export type DisplayState = QuoteStatus | "superseded";

const TONES: Record<DisplayState, BadgeTone> = {
  draft: "draft",
  sent: "neutral",
  accepted: "success",
  rejected: "neutral",
  expired: "warning",
  partially_invoiced: "neutral",
  invoiced: "success",
  superseded: "neutral",
};

const ICONS: Record<DisplayState, BadgeIcon> = {
  draft: "pencil",
  sent: "send",
  accepted: "check",
  rejected: "x",
  expired: "clock",
  partially_invoiced: "half",
  invoiced: "double-check",
  superseded: "layers",
};

export const statusTone = (s: DisplayState): BadgeTone => TONES[s];
export const statusIcon = (s: DisplayState): BadgeIcon => ICONS[s];

/** Filtros del listado (`?estado=`); «Facturados» reúne facturado en parte y facturado. */
export const FILTER_KEYS = [
  "all",
  "draft",
  "sent",
  "accepted",
  "rejected",
  "expired",
  "invoiced",
] as const;
export type FilterKey = (typeof FILTER_KEYS)[number];

export const FILTER_STATUSES: Record<FilterKey, QuoteStatus[]> = {
  all: [],
  draft: ["draft"],
  sent: ["sent"],
  accepted: ["accepted"],
  rejected: ["rejected"],
  expired: ["expired"],
  invoiced: ["partially_invoiced", "invoiced"],
};

export function isFilterKey(value: unknown): value is FilterKey {
  return typeof value === "string" && (FILTER_KEYS as readonly string[]).includes(value);
}

/**
 * Estado de una versión como chip: una versión enviada sustituida se ve «Sustituida» y la vigente
 * lleva el estado del presupuesto. Con una versión nueva en borrador, el servidor da el
 * presupuesto como `draft`, pero la vigente sigue enviada.
 */
export function versionDisplayState(
  quote: Pick<Quote, "status" | "in_force_version">,
  version: Pick<QuoteVersion, "state" | "version">,
): DisplayState {
  if (version.state !== "sent") return version.state;
  if (quote.in_force_version !== version.version || quote.status === "draft") return "sent";
  return quote.status;
}
