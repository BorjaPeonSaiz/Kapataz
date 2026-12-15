// Propuestas del asistente (docs/07 §8, ADR-018): tipos del contrato, validación al borde y
// llamadas a /api/pending-actions. La tarjeta se pinta solo con esto, nunca con el texto del
// modelo.
import { api } from "@/api/client";
import { call, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];

export type Proposal = S["PendingActionOut"];
export type ProposedQuote = S["ProposedQuoteOut"];
export type ProposalVerb = "confirm" | "discard";

const STATUSES: readonly string[] = ["pending", "confirmed", "executed", "discarded", "expired"];

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const filled = (v: unknown): v is string => typeof v === "string" && v !== "";

function isQuote(raw: unknown): boolean {
  return (
    isObj(raw) &&
    filled(raw.title) &&
    filled(raw.summary) &&
    isObj(raw.customer) &&
    filled(raw.customer.name) &&
    isObj(raw.totals) &&
    Array.isArray(raw.lines) &&
    raw.lines.length > 0 &&
    raw.lines.every((l) => isObj(l) && filled(l.description) && isObj(l.price_source))
  );
}

/**
 * La propuesta de un evento o de una respuesta, o null si no se reconoce. Sin título, resumen o
 * líneas, `quote` queda en null y la tarjeta no se puede confirmar.
 */
export function toProposal(raw: unknown): Proposal | null {
  if (!isObj(raw) || !filled(raw.id) || !filled(raw.expires_at)) return null;
  if (typeof raw.status !== "string" || !STATUSES.includes(raw.status)) return null;
  const proposal = raw as unknown as Proposal;
  return { ...proposal, quote: isQuote(raw.quote) ? proposal.quote : null };
}

const path = (id: string) => ({ params: { path: { pending_action_id: id } } });

export function getProposal(id: string): Promise<ApiResult<Proposal>> {
  return call(() => api.GET("/api/pending-actions/{pending_action_id}", path(id)));
}

/** Confirmar es idempotente: repetirlo tras una respuesta perdida devuelve lo mismo. */
export function decideProposal(id: string, verb: ProposalVerb): Promise<ApiResult<Proposal>> {
  return verb === "confirm"
    ? call(() => api.POST("/api/pending-actions/{pending_action_id}/confirm", path(id)))
    : call(() => api.POST("/api/pending-actions/{pending_action_id}/discard", path(id)));
}
