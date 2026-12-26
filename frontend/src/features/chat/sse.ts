// Eventos del chat sobre el lector de SSE genérico de lib/sse. Los tipos salen del contrato
// (docs/api/openapi.json → api/schema.d.ts); aquí solo se validan al borde, porque llegan
// como texto JSON.
import type { components } from "@/api/schema";
import type { SseEvent } from "@/lib/sse";
import { toProposal, type Proposal } from "./proposal";

export type ChatEntity = components["schemas"]["ChatEntityOut"];
export type ChatStep = components["schemas"]["ChatStepOut"];
export type ChatSources = components["schemas"]["ChatSourcesOut"];
export type ChatUsage = components["schemas"]["ChatUsageOut"];
export type ChatErrorCode = components["schemas"]["ChatErrorOut"]["code"];

// POST /api/chat: conversation → (tool, step | proposal)* → token* → sources → usage → done | error.
export type ChatEvent =
  | { kind: "conversation"; conversationId: string }
  | { kind: "tool"; tool: string }
  | { kind: "step"; step: ChatStep }
  | { kind: "proposal"; proposal: Proposal }
  | { kind: "token"; text: string }
  | { kind: "sources"; sources: ChatEntity[]; truncated: boolean }
  | { kind: "usage"; usage: ChatUsage }
  | { kind: "done" }
  | { kind: "error"; code: ChatErrorCode | "unknown"; detail: string; periodEnd: string | null }
  | { kind: "unknown" };

const UNKNOWN: ChatEvent = { kind: "unknown" };
const ERROR_CODES: readonly string[] = ["limit_reached", "unavailable", "other"];
const ENTITY_KINDS: readonly string[] = [
  "customer",
  "document",
  "invoice",
  "quote",
  "supplier",
  "purchase",
] satisfies ChatEntity["kind"][];
const DOCUMENT_TYPES: readonly string[] = [
  "invoice",
  "quote",
  "delivery_note",
  "offer",
] satisfies ChatEntity["document_type"][];

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

function toEntity(raw: unknown): ChatEntity | null {
  if (!isObj(raw)) return null;
  const id = str(raw.id);
  const documentType = str(raw.document_type);
  if (!id || typeof raw.kind !== "string" || !ENTITY_KINDS.includes(raw.kind)) return null;
  return {
    kind: raw.kind as ChatEntity["kind"],
    id,
    imported: raw.imported === true,
    document_type:
      documentType && DOCUMENT_TYPES.includes(documentType)
        ? (documentType as ChatEntity["document_type"])
        : null,
    number: str(raw.number),
    issue_date: str(raw.issue_date),
    customer_name: str(raw.customer_name),
    supplier_name: str(raw.supplier_name),
    quote_status: str(raw.quote_status) as ChatEntity["quote_status"],
  };
}

function toStep(raw: Obj): ChatStep | null {
  const tool = str(raw.tool);
  if (!tool) return null;
  const args: ChatStep["arguments"] = {};
  if (isObj(raw.arguments)) {
    for (const [key, value] of Object.entries(raw.arguments)) {
      if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
        args[key] = value;
      } else {
        const entity = toEntity(value);
        if (entity) args[key] = entity;
      }
    }
  }
  return {
    tool,
    arguments: args,
    row_count: typeof raw.row_count === "number" ? raw.row_count : null,
    failed: raw.failed === true,
  };
}

export function toChatEvent(ev: SseEvent): ChatEvent {
  let payload: unknown;
  try {
    payload = ev.data ? JSON.parse(ev.data) : null;
  } catch {
    payload = null;
  }
  const obj: Obj = isObj(payload) ? payload : {};
  switch (ev.event) {
    case "conversation": {
      const id = str(obj.conversation_id);
      return id ? { kind: "conversation", conversationId: id } : UNKNOWN;
    }
    case "tool": {
      const tool = str(obj.tool);
      return tool ? { kind: "tool", tool } : UNKNOWN;
    }
    case "step": {
      const step = toStep(obj);
      return step ? { kind: "step", step } : UNKNOWN;
    }
    case "proposal": {
      const proposal = toProposal(payload);
      return proposal ? { kind: "proposal", proposal } : UNKNOWN;
    }
    case "token":
      return typeof obj.text === "string" ? { kind: "token", text: obj.text } : UNKNOWN;
    case "sources": {
      const list = Array.isArray(obj.sources) ? obj.sources : [];
      const sources = list.map(toEntity).filter((e): e is ChatEntity => e !== null);
      return { kind: "sources", sources, truncated: obj.truncated === true };
    }
    case "usage": {
      const periodEnd = str(obj.period_end);
      if (typeof obj.percent_used !== "number") return UNKNOWN;
      return {
        kind: "usage",
        usage: {
          percent_used: obj.percent_used,
          near_limit: obj.near_limit === true,
          limit_reached: obj.limit_reached === true,
          period_end: periodEnd ?? "",
        },
      };
    }
    case "done":
      return { kind: "done" };
    case "error": {
      const code = str(obj.code);
      return {
        kind: "error",
        code: code && ERROR_CODES.includes(code) ? (code as ChatErrorCode) : "unknown",
        detail: str(obj.detail) ?? "",
        periodEnd: str(obj.period_end),
      };
    }
    default:
      return UNKNOWN;
  }
}
