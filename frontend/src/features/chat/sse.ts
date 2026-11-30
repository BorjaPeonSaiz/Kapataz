// Eventos del chat sobre el lector de SSE genérico de lib/sse.
import type { SseEvent } from "@/lib/sse";

// Eventos del chat (ver contrato de POST /api/chat): token {"text"}, done y error {"detail"}.
export type ChatEvent =
  | { kind: "token"; text: string }
  | { kind: "done" }
  | { kind: "error"; detail: string }
  | { kind: "unknown" };

export function toChatEvent(ev: SseEvent): ChatEvent {
  let payload: unknown;
  try {
    payload = ev.data ? JSON.parse(ev.data) : null;
  } catch {
    payload = null;
  }
  const obj = (typeof payload === "object" && payload !== null ? payload : {}) as Record<
    string,
    unknown
  >;
  switch (ev.event) {
    case "token":
      return typeof obj.text === "string" ? { kind: "token", text: obj.text } : { kind: "unknown" };
    case "done":
      return { kind: "done" };
    case "error":
      return { kind: "error", detail: typeof obj.detail === "string" ? obj.detail : "" };
    default:
      return { kind: "unknown" };
  }
}
