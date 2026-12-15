// Persistencia de la conversación en sessionStorage (docs/06-diseno-chat.md §10): ligada a la
// cuenta, con los últimos 50 mensajes y sin lo que no debe sobrevivir a una recarga (los pasos
// del panel con los textos de búsqueda y el texto en curso). Si el almacenamiento falla
// (cuota, modo privado), la conversación sigue en memoria sin avisar.
import type { ChatEntity } from "./sse";

const KEY = "kapataz.chat";
const VERSION = 1;
export const MAX_STORED_MESSAGES = 50;

export interface StoredMessage {
  id: number;
  role: "user" | "assistant";
  text: string;
  failed?: boolean;
  /** La respuesta tuvo panel «Cómo lo he calculado» (que no se reconstruye al recargar). */
  hadDetail?: boolean;
  sources?: ChatEntity[];
  sourcesTruncated?: boolean;
  /** Propuesta de la respuesta: solo su identificador; su contenido y estado los da el servidor. */
  proposalId?: string;
}

export interface StoredChat {
  conversationId: string | null;
  messages: StoredMessage[];
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function toMessage(raw: unknown): StoredMessage | null {
  if (!isObj(raw)) return null;
  if (typeof raw.id !== "number" || typeof raw.text !== "string") return null;
  if (raw.role !== "user" && raw.role !== "assistant") return null;
  const message: StoredMessage = { id: raw.id, role: raw.role, text: raw.text };
  if (raw.failed === true) message.failed = true;
  if (raw.hadDetail === true) message.hadDetail = true;
  if (Array.isArray(raw.sources) && raw.sources.length > 0) {
    message.sources = raw.sources.filter(isObj) as unknown as ChatEntity[];
    if (raw.sourcesTruncated === true) message.sourcesTruncated = true;
  }
  if (raw.role === "assistant" && typeof raw.proposalId === "string" && raw.proposalId) {
    message.proposalId = raw.proposalId;
  }
  return message;
}

export function saveChat(accountId: string, chat: StoredChat): void {
  try {
    const messages = chat.messages.slice(-MAX_STORED_MESSAGES).map((m) => {
      const out: StoredMessage = { id: m.id, role: m.role, text: m.text };
      if (m.failed) out.failed = true;
      if (m.hadDetail) out.hadDetail = true;
      if (m.sources?.length) {
        out.sources = m.sources;
        if (m.sourcesTruncated) out.sourcesTruncated = true;
      }
      if (m.proposalId) out.proposalId = m.proposalId;
      return out;
    });
    sessionStorage.setItem(
      KEY,
      JSON.stringify({
        version: VERSION,
        accountId,
        conversationId: chat.conversationId,
        messages,
      }),
    );
  } catch {
    // Cuota llena o almacenamiento bloqueado: se sigue en memoria.
  }
}

/** Lo guardado para esa cuenta; null si no hay nada, es de otra cuenta o de otro esquema. */
export function loadChat(accountId: string): StoredChat | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const data: unknown = JSON.parse(raw);
    if (!isObj(data) || data.version !== VERSION || data.accountId !== accountId) return null;
    if (!Array.isArray(data.messages)) return null;
    const messages = data.messages.map(toMessage).filter((m): m is StoredMessage => m !== null);
    const conversationId = typeof data.conversationId === "string" ? data.conversationId : null;
    return { conversationId, messages };
  } catch {
    return null;
  }
}

export function clearChat(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // Sin almacenamiento no hay nada que borrar.
  }
}

// Aviso de uso cerrado: se recuerda por periodo, sin datos personales (la clave lleva el
// `period_end`, que es el mismo para todas las cuentas).
const DISMISSED_PREFIX = "kapataz.chat.usageDismissed.";

export function isUsageDismissed(periodEnd: string): boolean {
  try {
    return localStorage.getItem(DISMISSED_PREFIX + periodEnd) === "1";
  } catch {
    return false;
  }
}

export function dismissUsage(periodEnd: string): void {
  try {
    localStorage.setItem(DISMISSED_PREFIX + periodEnd, "1");
  } catch {
    // Sin almacenamiento, el aviso solo se cierra hasta la próxima recarga.
  }
}
