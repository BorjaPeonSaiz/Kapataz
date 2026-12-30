import { computed, ref } from "vue";
import { defineStore } from "pinia";
import { api } from "@/api/client";
import { PROBLEM, problemType } from "@/api/problem";
import type { Proposal } from "@/features/chat/proposal";
import { toChatEvent, type ChatStep, type ChatUsage } from "@/features/chat/sse";
import {
  clearChat,
  deletedElsewhere,
  dismissUsage,
  isUsageDismissed,
  loadChat,
  saveChat,
  type StoredMessage,
} from "@/features/chat/storage";
import { isProposalTool } from "@/features/chat/tools";
import { getConversation } from "@/features/conversations/api";
import { readSse } from "@/lib/sse";
import { trackUnsaved } from "@/lib/unsavedWork";
import { useSessionStore } from "@/stores/session";

export interface ChatMessage extends StoredMessage {
  /** Pasos del panel «Cómo lo he calculado»: solo en vivo, nunca se guardan. */
  steps?: ChatStep[];
}

/**
 * Qué impide o avisa en el chat. `limit` y `subscription` bloquean el campo; `offline`,
 * `unavailable` y `other` se reintentan; `gone` es informativo (la conversación caducó);
 * `busy` es el 429 del servidor (turno en curso o demasiados seguidos): el texto vuelve al campo.
 */
export type ChatProblem =
  "offline" | "unavailable" | "other" | "limit" | "subscription" | "gone" | "busy" | null;

// Lo que espera «Parar» a que el servidor diga qué conversación ha empezado.
const STOP_WAIT_MS = 2_000;
/** Qué pasa al reabrir una conversación; `busy`: hay una respuesta en curso. */
export type OpenResult = "opened" | "busy" | "gone" | "offline" | "failed";

// Sin ningún evento nuevo durante tanto tiempo, el turno se considera lento.
const SLOW_AFTER_MS = 10_000;

export const useChatStore = defineStore("chat", () => {
  const session = useSessionStore();

  const messages = ref<ChatMessage[]>([]);
  const conversationId = ref<string | null>(null);
  /** La conversación reabierta tiene mensajes más antiguos, que no se enseñan. */
  const truncated = ref(false);
  // Texto del asistente que está llegando. null = no hay respuesta en curso.
  const pending = ref<string | null>(null);
  // Herramienta que se está consultando ahora (se retira al llegar el primer texto) y la
  // primera del turno, que es la que se anuncia.
  const activeTool = ref<string | null>(null);
  const firstTool = ref<string | null>(null);
  const slow = ref(false);
  const problem = ref<ChatProblem>(null);
  // Solo con un código de error que la SPA no conoce.
  const problemDetail = ref("");
  const limitEnd = ref<string | null>(null);
  // Segundos de `Retry-After` del 429 (`busy`), si venían.
  const retryAfter = ref<number | null>(null);
  const usage = ref<ChatUsage | null>(null);
  const dismissedPeriods = ref<string[]>([]);
  // «fresh»: banda de «Conversación nueva» con «Deshacer»; «restored»: tras deshacer.
  const newState = ref<"fresh" | "restored" | null>(null);
  // Propuestas de la conversación según el servidor, por identificador. Solo en memoria: al
  // recargar, cada tarjeta vuelve a pedir la suya.
  const proposals = ref<Record<string, Proposal>>({});
  // Texto que vuelve al campo porque no llegó a enviarse (límite, conversación caducada).
  const draftToRestore = ref<string | null>(null);

  const sending = computed(() => pending.value !== null);
  // También desde otra pantalla: el turno sigue aunque se salga del chat.
  trackUnsaved(() => sending.value || draftToRestore.value !== null);
  const blocked = computed(() => problem.value === "limit" || problem.value === "subscription");
  const usageNotice = computed(() => {
    const u = usage.value;
    if (!u || !u.near_limit || u.limit_reached || u.percent_used >= 100) return null;
    return dismissedPeriods.value.includes(u.period_end) || isUsageDismissed(u.period_end)
      ? null
      : u;
  });
  // El último mensaje es del usuario y nadie le ha respondido.
  const unansweredId = computed(() => {
    const last = messages.value[messages.value.length - 1];
    return last && last.role === "user" && !sending.value ? last.id : null;
  });

  let nextId = 1;
  let slowTimer: ReturnType<typeof setTimeout> | null = null;
  // Época de sesión (sube con cada reset) y controlador del turno en curso.
  let epoch = 0;
  let turnController: AbortController | null = null;
  /** Se ha pulsado «Parar» y la respuesta todavía no se ha cortado. */
  const stopping = ref(false);
  let stopTimer: ReturnType<typeof setTimeout> | null = null;
  /** Las que se han borrado: una respuesta que venía de camino no las devuelve a la pantalla. */
  const forgotten = new Set<string>();
  let snapshot: {
    messages: ChatMessage[];
    conversationId: string | null;
    truncated: boolean;
  } | null = null;

  function armSlow() {
    if (slowTimer) clearTimeout(slowTimer);
    slow.value = false;
    slowTimer = setTimeout(() => {
      slow.value = true;
    }, SLOW_AFTER_MS);
  }

  function endTurn() {
    if (slowTimer) clearTimeout(slowTimer);
    slowTimer = null;
    slow.value = false;
    if (stopTimer) clearTimeout(stopTimer);
    stopTimer = null;
    stopping.value = false;
    pending.value = null;
    activeTool.value = null;
    firstTool.value = null;
  }

  function persist() {
    const owner = session.user;
    if (!owner) return;
    if (messages.value.length === 0) clearChat();
    else
      saveChat(owner, {
        conversationId: conversationId.value,
        messages: messages.value,
        truncated: truncated.value,
      });
  }

  /** Recupera la conversación guardada de esta cuenta, si la hay (al abrir la vista). */
  function restore() {
    const owner = session.user;
    if (!owner || sending.value || messages.value.length > 0) return;
    const stored = loadChat(owner);
    if (!stored || stored.messages.length === 0) return;
    messages.value = stored.messages;
    conversationId.value = stored.conversationId;
    truncated.value = stored.truncated === true;
    nextId = Math.max(...stored.messages.map((m) => m.id)) + 1;
  }

  function removeLastUserMessage() {
    const last = messages.value[messages.value.length - 1];
    if (last?.role === "user") messages.value.pop();
  }

  function fail(kind: Exclude<ChatProblem, null>, detail = "") {
    problem.value = kind;
    problemDetail.value = detail;
  }

  /** Guarda lo que dice el servidor de una propuesta, si su mensaje sigue en la conversación. */
  function setProposal(proposal: Proposal) {
    const known = [...messages.value, ...(snapshot?.messages ?? [])];
    if (known.some((m) => m.proposalId === proposal.id)) proposals.value[proposal.id] = proposal;
  }

  function finishAnswer(
    steps: ChatStep[],
    sources: ChatMessage["sources"],
    sourcesTruncated: boolean,
    proposal: Proposal | null,
  ) {
    const text = pending.value ?? "";
    const shown = steps.filter((s) => !isProposalTool(s.tool));
    if (text || proposal) {
      messages.value.push({
        id: nextId++,
        role: "assistant",
        text,
        hadDetail: shown.length > 0 || undefined,
        sources: sources?.length ? sources : undefined,
        sourcesTruncated: sources?.length && sourcesTruncated ? true : undefined,
        steps: shown.length > 0 ? shown : undefined,
        proposalId: proposal?.id,
      });
      if (proposal) setProposal(proposal);
    }
  }

  /** «Parar»: lo recibido se queda, y dice que está a medias aunque no llegara a haber texto. */
  function finishStopped(text: string, proposal: Proposal | null) {
    messages.value.push({
      id: nextId++,
      role: "assistant",
      text,
      stopped: true,
      proposalId: proposal?.id,
    });
    if (proposal) setProposal(proposal);
  }

  function finishCut(text: string, proposal: Proposal | null) {
    // Un texto a medias queda como respuesta cortada; sin texto, el mensaje queda sin respuesta.
    // Una propuesta ya guardada se enseña siempre: se puede confirmar aunque el turno se corte.
    if (!text && !proposal) return;
    messages.value.push({
      id: nextId++,
      role: "assistant",
      text,
      failed: text ? true : undefined,
      proposalId: proposal?.id,
    });
    if (proposal) setProposal(proposal);
  }

  async function runTurn(message: string) {
    const steps: ChatStep[] = [];
    let sources: ChatMessage["sources"];
    let sourcesTruncated = false;
    let turnUsage: ChatUsage | null = null;
    let proposal: Proposal | null = null;
    let gotEvent = false;
    let ended = false;

    // Un reset() (logout, 401, cambio de cuenta) aborta el turno y sube la época: lo que llegue
    // después de eso ya no pertenece a esta sesión y se descarta sin tocar nada.
    const controller = new AbortController();
    turnController = controller;
    const myEpoch = epoch;
    const stale = () => epoch !== myEpoch;

    pending.value = "";
    activeTool.value = null;
    firstTool.value = null;
    armSlow();

    try {
      const { data, error, response } = await api.POST("/api/chat", {
        body: {
          message,
          ...(conversationId.value ? { conversation_id: conversationId.value } : {}),
        },
        parseAs: "stream",
        signal: controller.signal,
      });
      if (stale()) return;
      if (!response.ok || !data) {
        endTurn();
        const type = problemType(error);
        if (type === PROBLEM.subscriptionInactive) fail("subscription");
        else if (type === PROBLEM.conversationNotFound) {
          // Caducó (90 días) o se borró en otro sitio: se empieza una nueva, sin nada de la
          // anterior, y el texto vuelve al campo.
          empty();
          fail("gone");
          draftToRestore.value = message;
        } else if (response.status === 429 && type === PROBLEM.tooManyRequests) {
          // El servidor no distingue «turno en curso» de «demasiados seguidos»: un solo aviso.
          // No se envió nada: el texto vuelve al campo (D2).
          removeLastUserMessage();
          const wait = Number(response.headers.get("Retry-After"));
          retryAfter.value = Number.isFinite(wait) && wait > 0 ? Math.ceil(wait) : null;
          fail("busy");
          draftToRestore.value = message;
        } else fail(response.status >= 500 ? "unavailable" : "other");
        persist();
        return;
      }

      for await (const ev of readSse(data, controller.signal)) {
        if (stale()) return;
        const e = toChatEvent(ev);
        if (e.kind === "unknown") continue;
        gotEvent = true;
        armSlow();
        if (e.kind === "conversation") {
          conversationId.value = e.conversationId;
          if (stopping.value) controller.abort();
        } else if (e.kind === "tool") {
          if (pending.value === "") activeTool.value = e.tool;
          firstTool.value ??= e.tool;
        } else if (e.kind === "step") steps.push(e.step);
        else if (e.kind === "proposal") proposal = e.proposal;
        else if (e.kind === "token") {
          activeTool.value = null;
          pending.value = (pending.value ?? "") + e.text;
        } else if (e.kind === "sources") {
          sources = e.sources;
          sourcesTruncated = e.truncated;
        } else if (e.kind === "usage") turnUsage = e.usage;
        else if (e.kind === "done") {
          ended = true;
          finishAnswer(steps, sources, sourcesTruncated, proposal);
          if (turnUsage) {
            usage.value = turnUsage;
            if (turnUsage.limit_reached || turnUsage.percent_used >= 100) {
              limitEnd.value = turnUsage.period_end || null;
              fail("limit");
            }
          }
          break;
        } else if (e.kind === "error") {
          ended = true;
          const text = pending.value ?? "";
          if (e.code === "limit_reached") {
            limitEnd.value = e.periodEnd;
            fail("limit");
            if (text || proposal) finishCut(text, proposal);
            else {
              // No llegó a responder: el mensaje vuelve al campo para no perderlo.
              removeLastUserMessage();
              draftToRestore.value = message;
            }
          } else {
            if (e.code === "unavailable") fail("unavailable");
            else if (e.code === "other") fail("other");
            else fail("other", e.detail);
            finishCut(text, proposal);
          }
          break;
        }
      }
      if (stale()) return;
      if (!ended) {
        // El flujo se cerró sin `done` ni `error`: lo ha parado el usuario o se ha cortado.
        if (stopping.value) finishStopped(pending.value ?? "", proposal);
        else {
          fail("unavailable");
          finishCut(pending.value ?? "", proposal);
        }
      }
    } catch {
      // Turno abortado por un reset(): sin error ni escritura alguna.
      if (stale()) return;
      if (stopping.value) finishStopped(pending.value ?? "", proposal);
      else {
        // Sin red (nada llegó: no se envió) o corte a mitad de la respuesta.
        fail(gotEvent ? "unavailable" : "offline");
        finishCut(pending.value ?? "", proposal);
      }
    }
    if (turnController === controller) turnController = null;
    endTurn();
    persist();
  }

  /**
   * Corta la respuesta en curso. El servidor cierra el turno al irse el navegador. En una
   * conversación nueva espera antes a saber cuál es, que es lo primero que llega: sin ella, el
   * siguiente mensaje empezaría otra.
   */
  function stop() {
    if (!sending.value || stopping.value) return;
    stopping.value = true;
    const controller = turnController;
    if (conversationId.value) controller?.abort();
    else stopTimer = setTimeout(() => controller?.abort(), STOP_WAIT_MS);
  }

  async function send(text: string, options: { retry?: boolean } = {}) {
    const message = text.trim();
    if (!message || sending.value || blocked.value) return;
    problem.value = null;
    problemDetail.value = "";
    retryAfter.value = null;
    newState.value = null;
    snapshot = null;
    if (!options.retry) messages.value.push({ id: nextId++, role: "user", text: message });
    persist();
    await runTurn(message);
  }

  const isCardOnly = (m: ChatMessage) => m.role === "assistant" && !m.text && !!m.proposalId;

  /** Reenvía el último mensaje del usuario sin duplicar su burbuja. */
  async function retry() {
    if (sending.value || blocked.value) return;
    const last = messages.value[messages.value.length - 1];
    if (last?.role === "assistant" && last.failed) {
      messages.value.pop();
      // La respuesta cortada se va, pero su propuesta sigue viva: queda solo la tarjeta.
      const { id, proposalId } = last;
      if (proposalId) messages.value.push({ id, role: "assistant", text: "", proposalId });
    }
    let at = messages.value.length - 1;
    while (at >= 0 && isCardOnly(messages.value[at]!)) at--;
    const user = messages.value[at];
    if (user?.role !== "user") return;
    await send(user.text, { retry: true });
  }

  /**
   * Vuelve a una conversación guardada en el servidor, y la deja como la actual. Con `signal`
   * abortada, quien la pidió ya se ha ido y no se cambia nada.
   */
  async function open(id: string, signal?: AbortSignal): Promise<OpenResult> {
    restore();
    if (sending.value) return "busy";
    // Ya está aquí, y con las fuentes y los pasos que el servidor no guarda.
    const here = () => id === conversationId.value && messages.value.length > 0;
    if (here() && !truncated.value) return "opened";
    const myEpoch = epoch;
    const r = await getConversation(id, signal);
    if (epoch !== myEpoch || signal?.aborted) return "failed";
    // Se ha borrado mientras llegaba.
    if (forgotten.has(id)) return "gone";
    if (sending.value) return "busy";
    if (!r.ok && r.status === 404) {
      forget(id);
      return "gone";
    }
    // Lo que ya se tiene de ella vale, aunque no se haya podido completar.
    if (!r.ok && here()) return "opened";
    if (!r.ok) return r.offline ? "offline" : "failed";
    messages.value = r.data.messages.map((m) => ({
      id: nextId++,
      role: m.role,
      text: m.text,
      hadDetail: m.had_detail || undefined,
      reopened: m.had_detail || undefined,
      proposalId: m.proposal_id ?? undefined,
    }));
    conversationId.value = r.data.id;
    truncated.value = r.data.truncated;
    proposals.value = {};
    leaveNew();
    persist();
    return "opened";
  }

  /** Sin mensajes ni conversación: tampoco el contenido de sus propuestas. */
  function empty() {
    messages.value = [];
    conversationId.value = null;
    truncated.value = false;
    proposals.value = {};
  }

  /** La conversación se ha borrado: no queda nada de ella en esta pestaña. */
  function forget(id: string) {
    forgotten.add(id);
    restore();
    if (snapshot?.conversationId === id) {
      snapshot = null;
      newState.value = null;
      proposals.value = {};
    }
    if (conversationId.value !== id) return;
    // Si está respondiendo, lo que llegue ya no es de ninguna conversación.
    epoch++;
    turnController?.abort();
    turnController = null;
    endTurn();
    empty();
    clearProblem();
    clearChat();
  }
  window.addEventListener("storage", (event) => {
    const id = deletedElsewhere(event);
    if (id) forget(id);
  });

  function clearProblem() {
    if (blocked.value) return;
    problem.value = null;
    problemDetail.value = "";
  }

  /** La conversación nueva deja de poder deshacerse. */
  function leaveNew() {
    snapshot = null;
    newState.value = null;
    clearProblem();
  }

  /** Vacía la conversación (con copia para «Deshacer»); no borra nada del servidor. */
  function startNew() {
    if (sending.value || messages.value.length === 0) return;
    snapshot = {
      messages: messages.value,
      conversationId: conversationId.value,
      truncated: truncated.value,
    };
    messages.value = [];
    conversationId.value = null;
    truncated.value = false;
    clearProblem();
    newState.value = "fresh";
    clearChat();
  }

  function undoNew() {
    if (!snapshot || sending.value) return;
    messages.value = snapshot.messages;
    conversationId.value = snapshot.conversationId;
    truncated.value = snapshot.truncated;
    snapshot = null;
    newState.value = "restored";
    persist();
  }

  /**
   * El servidor dice que no hay chat fuera de un turno (la voz, docs/09 §6): el chat pasa a su
   * estado de límite o de suscripción y el campo se bloquea.
   */
  function blockAssistant(kind: "limit" | "subscription", periodEnd: string | null = null) {
    if (kind === "limit") limitEnd.value = periodEnd;
    fail(kind);
  }

  function dismissUsageNotice() {
    const u = usage.value;
    if (!u) return;
    dismissedPeriods.value.push(u.period_end);
    dismissUsage(u.period_end);
  }

  /** Cierre de sesión, 401 o cambio de cuenta: no queda nada en memoria ni en el almacenamiento. */
  function reset() {
    epoch++;
    turnController?.abort();
    turnController = null;
    endTurn();
    messages.value = [];
    conversationId.value = null;
    truncated.value = false;
    problem.value = null;
    problemDetail.value = "";
    limitEnd.value = null;
    retryAfter.value = null;
    usage.value = null;
    newState.value = null;
    draftToRestore.value = null;
    proposals.value = {};
    snapshot = null;
    clearChat();
  }

  // Cualquier cierre de sesión (logout, 401 de cualquier flujo) vacía también el store.
  session.onClear(reset);

  return {
    messages,
    conversationId,
    truncated,
    pending,
    activeTool,
    firstTool,
    slow,
    problem,
    problemDetail,
    limitEnd,
    retryAfter,
    usage,
    usageNotice,
    newState,
    draftToRestore,
    proposals,
    sending,
    blocked,
    unansweredId,
    restore,
    setProposal,
    send,
    retry,
    stop,
    stopping,
    open,
    forget,
    startNew,
    undoNew,
    blockAssistant,
    dismissUsageNotice,
    reset,
  };
});
