// Persistencia de la conversación en sessionStorage (docs/06-diseno-chat.md §10): ligada al
// usuario, con los últimos 50 mensajes y sin lo que no debe sobrevivir a una recarga (los pasos
// del panel con los textos de búsqueda y el texto en curso). Si el almacenamiento falla
// (cuota, modo privado), la conversación sigue en memoria sin avisar.
import type { ChatEntity } from "./sse";

const KEY = "kapataz.chat";
const VERSION = 2;
export const MAX_STORED_MESSAGES = 50;

export interface StoredMessage {
  id: number;
  role: "user" | "assistant";
  text: string;
  failed?: boolean;
  /** El usuario pulsó «Parar»: `text` es lo que había llegado, o nada. */
  stopped?: boolean;
  /** La respuesta tuvo panel «Cómo lo he calculado» (que no se reconstruye al recargar). */
  hadDetail?: boolean;
  /** Viene del servidor, que no guarda ni las fuentes ni el panel. */
  reopened?: boolean;
  sources?: ChatEntity[];
  sourcesTruncated?: boolean;
  /** Propuesta de la respuesta: solo su identificador; su contenido y estado los da el servidor. */
  proposalId?: string;
}

export interface StoredChat {
  conversationId: string | null;
  messages: StoredMessage[];
  /** Hay mensajes más antiguos que no están aquí. */
  truncated?: boolean;
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function toMessage(raw: unknown): StoredMessage | null {
  if (!isObj(raw)) return null;
  if (typeof raw.id !== "number" || typeof raw.text !== "string") return null;
  if (raw.role !== "user" && raw.role !== "assistant") return null;
  const message: StoredMessage = { id: raw.id, role: raw.role, text: raw.text };
  if (raw.failed === true) message.failed = true;
  if (raw.stopped === true) message.stopped = true;
  if (raw.hadDetail === true) message.hadDetail = true;
  if (raw.reopened === true) message.reopened = true;
  if (Array.isArray(raw.sources) && raw.sources.length > 0) {
    message.sources = raw.sources.filter(isObj) as unknown as ChatEntity[];
    if (raw.sourcesTruncated === true) message.sourcesTruncated = true;
  }
  if (raw.role === "assistant" && typeof raw.proposalId === "string" && raw.proposalId) {
    message.proposalId = raw.proposalId;
  }
  return message;
}

/** De quién es: el mismo usuario tiene dos espacios, su cuenta y la demostración. */
export interface ChatOwner {
  user_id: string;
  space: string;
}

export function saveChat(owner: ChatOwner, chat: StoredChat): void {
  try {
    const messages = chat.messages.slice(-MAX_STORED_MESSAGES).map((m) => {
      const out: StoredMessage = { id: m.id, role: m.role, text: m.text };
      if (m.failed) out.failed = true;
      if (m.stopped) out.stopped = true;
      if (m.hadDetail) out.hadDetail = true;
      if (m.reopened) out.reopened = true;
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
        userId: owner.user_id,
        space: owner.space,
        conversationId: chat.conversationId,
        messages,
        truncated: chat.truncated || chat.messages.length > MAX_STORED_MESSAGES,
      }),
    );
  } catch {
    // Cuota llena o almacenamiento bloqueado: se sigue en memoria.
  }
}

/** Lo guardado de ese usuario en ese espacio; null si no hay nada, es de otro o de otro esquema. */
export function loadChat(owner: ChatOwner): StoredChat | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const data: unknown = JSON.parse(raw);
    if (!isObj(data) || data.version !== VERSION) return null;
    if (data.userId !== owner.user_id || data.space !== owner.space) return null;
    if (!Array.isArray(data.messages)) return null;
    const messages = data.messages.map(toMessage).filter((m): m is StoredMessage => m !== null);
    const conversationId = typeof data.conversationId === "string" ? data.conversationId : null;
    return { conversationId, messages, truncated: data.truncated === true };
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

// Marca de un instante, solo con el identificador: las demás pestañas reciben el evento `storage`.
const DELETED = "kapataz.chat.deleted";

/** Avisa a las demás pestañas de que una conversación se ha borrado. */
export function tellDeleted(conversationId: string): void {
  try {
    localStorage.setItem(DELETED, conversationId);
    localStorage.removeItem(DELETED);
  } catch {
    // Sin almacenamiento se enteran al escribir en ella: el servidor responde que no existe.
  }
}

/** La conversación que otra pestaña acaba de borrar, si el evento es ese. */
export const deletedElsewhere = (event: StorageEvent) =>
  event.key === DELETED ? event.newValue : null;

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
