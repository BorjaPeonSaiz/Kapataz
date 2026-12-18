// Propuestas del asistente (docs/07 §8, ADR-018): tipos del contrato, validación al borde y
// llamadas a /api/pending-actions. La tarjeta se pinta solo con esto, nunca con el texto del
// modelo.
import { api } from "@/api/client";
import { call, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];

export type Proposal = S["PendingActionOut"];
export type ProposalTool = Proposal["tool"];
export type ProposedQuote = S["ProposedQuoteOut"];
export type ProposedInvoice = S["ProposedInvoiceOut"];
export type ProposedInvoiceDraft = S["ProposedInvoiceDraftOut"];
export type ProposedCorrection = S["ProposedCorrectionOut"];
export type ProposedPayment = S["ProposedPaymentOut"];
export type ProposalVerb = "confirm" | "discard";

const STATUSES: readonly string[] = ["pending", "confirmed", "executed", "discarded", "expired"];

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const filled = (v: unknown): v is string => typeof v === "string" && v !== "";
const money = (v: unknown): v is string => typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v);

function hasTitle(raw: unknown): raw is Obj {
  return isObj(raw) && filled(raw.title) && typeof raw.summary === "string";
}

function isQuote(raw: unknown): boolean {
  return (
    hasTitle(raw) &&
    filled(raw.summary) &&
    isObj(raw.customer) &&
    filled(raw.customer.name) &&
    isObj(raw.totals) &&
    Array.isArray(raw.lines) &&
    raw.lines.length > 0 &&
    raw.lines.every((l) => isObj(l) && filled(l.description) && isObj(l.price_source))
  );
}

const optionalText = (v: unknown) => v === null || typeof v === "string";

function isDraft(raw: unknown): boolean {
  return (
    isObj(raw) &&
    optionalText(raw.description) &&
    money(raw.base) &&
    money(raw.tax) &&
    money(raw.total) &&
    Array.isArray(raw.lines) &&
    raw.lines.every((l) => isObj(l) && filled(l.description) && money(l.amount))
  );
}

const isReference = (raw: unknown) => isObj(raw) && filled(raw.id);

function isInvoice(raw: unknown): boolean {
  return (
    hasTitle(raw) &&
    isObj(raw.customer) &&
    filled(raw.customer.name) &&
    Array.isArray(raw.drafts) &&
    raw.drafts.length > 0 &&
    raw.drafts.every(isDraft) &&
    Array.isArray(raw.warnings)
  );
}

function isCorrection(raw: unknown): boolean {
  return (
    hasTitle(raw) &&
    isReference(raw.invoice) &&
    filled(raw.cause) &&
    Array.isArray(raw.changes) &&
    (raw.advance === null ||
      (isObj(raw.advance) && money(raw.advance.invoiced) && money(raw.advance.collected))) &&
    isDraft(raw.draft) &&
    isObj(raw.balance_after) &&
    filled(raw.balance_after.status)
  );
}

function isPayment(raw: unknown): boolean {
  return (
    hasTitle(raw) &&
    isReference(raw.invoice) &&
    money(raw.amount) &&
    filled(raw.paid_at) &&
    filled(raw.method) &&
    money(raw.pending_after)
  );
}

// Qué carga corresponde a cada herramienta: una carga de otra no se enseña.
const CONTENT = {
  proponer_presupuesto: ["quote", isQuote],
  proponer_factura: ["invoice", isInvoice],
  proponer_rectificativa: ["correction", isCorrection],
  proponer_cobro: ["payment", isPayment],
} as const satisfies Record<ProposalTool, readonly [string, (raw: unknown) => boolean]>;

/**
 * La propuesta de un evento o de una respuesta, o null si no se reconoce. Solo se conserva la
 * carga de su herramienta, y solo si se entiende; si no, queda en null y la tarjeta no se puede
 * confirmar.
 */
export function toProposal(raw: unknown): Proposal | null {
  if (!isObj(raw) || !filled(raw.id) || !filled(raw.expires_at)) return null;
  if (typeof raw.status !== "string" || !STATUSES.includes(raw.status)) return null;
  const proposal = raw as unknown as Proposal;
  const known = typeof raw.tool === "string" && raw.tool in CONTENT;
  const [field, valid] = known ? CONTENT[raw.tool as ProposalTool] : [null, () => false];
  const keep = (name: string) => (field === name && valid(raw[name]) ? raw[name] : null);
  return {
    ...proposal,
    quote: keep("quote") as ProposedQuote | null,
    invoice: keep("invoice") as ProposedInvoice | null,
    correction: keep("correction") as ProposedCorrection | null,
    payment: keep("payment") as ProposedPayment | null,
  };
}

/** El contenido firmado que enseña la tarjeta, sea de la herramienta que sea. */
export function contentOf(p: Proposal | null) {
  return p ? (p.quote ?? p.invoice ?? p.correction ?? p.payment) : null;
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
