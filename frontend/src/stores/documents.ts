import { ref, watch } from "vue";
import { defineStore } from "pinia";
import { readSse, type SseEvent } from "@/features/chat/sse";
import {
  listDocuments,
  openDocumentEvents,
  approveDocument,
  excludeDocument,
  reclassifyDocument,
  reopenDocument,
  retryDocument,
  type ApiFailure,
  type ApiResult,
  type ApproveBody,
  type DocumentDetail,
  type DocumentKind,
  type DocumentProgress,
  type DocumentStatus,
  type DocumentSummary,
} from "@/features/documents/api";
import { useSessionStore } from "@/stores/session";

export type DocumentsProblem = "offline" | "server" | null;

const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30_000;
const STATUSES = new Set<string>([
  "uploaded",
  "read",
  "needs_review",
  "ready",
  "approved",
  "discarded",
  "excluded",
  "failed",
]);

/** Valida el payload del evento `document`; lo que no encaje se ignora. */
export function parseProgress(data: string): DocumentProgress | null {
  let payload: unknown;
  try {
    payload = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof payload !== "object" || payload === null) return null;
  const p = payload as Record<string, unknown>;
  if (typeof p.id !== "string" || typeof p.status !== "string" || !STATUSES.has(p.status)) {
    return null;
  }
  return p as unknown as DocumentProgress;
}

export const useDocumentsStore = defineStore("documents", () => {
  const items = ref<DocumentSummary[]>([]);
  const nextCursor = ref<string | null>(null);
  const filter = ref<DocumentStatus[]>([]);
  const loading = ref(false);
  const loadingMore = ref(false);
  const loaded = ref(false);
  const problem = ref<DocumentsProblem>(null);
  const connected = ref(false);
  // Se perdió un flujo que ya estaba abierto: la pantalla avisa de que puede estar desfasada.
  const lost = ref(false);

  let listSeq = 0;
  let abort: AbortController | null = null;
  let running = false;
  // Vistas que usan el flujo (lista y revisión): el último en irse lo cierra.
  let users = 0;

  function fail(f: ApiFailure) {
    if (f.status === 401) {
      useSessionStore().clear();
      return;
    }
    problem.value = "server";
  }

  /** Relee la primera página con el filtro actual. Una respuesta vieja no pisa a una nueva. */
  async function load() {
    const seq = ++listSeq;
    loading.value = true;
    problem.value = null;
    try {
      const r = await listDocuments({ status: filter.value });
      if (seq !== listSeq) return;
      if (r.ok) {
        items.value = r.data.items;
        nextCursor.value = r.data.next_cursor;
        loaded.value = true;
      } else fail(r);
    } catch {
      if (seq === listSeq) problem.value = "offline";
    } finally {
      if (seq === listSeq) loading.value = false;
    }
  }

  async function loadMore() {
    if (!nextCursor.value || loadingMore.value || loading.value) return;
    const seq = listSeq;
    loadingMore.value = true;
    try {
      const r = await listDocuments({ status: filter.value, cursor: nextCursor.value });
      if (seq !== listSeq) return;
      if (r.ok) {
        const known = new Set(items.value.map((d) => d.id));
        items.value.push(...r.data.items.filter((d) => !known.has(d.id)));
        nextCursor.value = r.data.next_cursor;
      } else fail(r);
    } catch {
      if (seq === listSeq) problem.value = "offline";
    } finally {
      loadingMore.value = false;
    }
  }

  async function setFilter(status: DocumentStatus[]) {
    filter.value = [...status];
    await load();
  }

  function applyProgress(p: DocumentProgress) {
    const idx = items.value.findIndex((d) => d.id === p.id);
    const matches = filter.value.length === 0 || filter.value.includes(p.status);
    if (idx === -1) {
      // Documento que la página cargada no tiene (recién subido, o fuera de ella).
      if (matches) void load();
      return;
    }
    if (!matches) {
      items.value.splice(idx, 1);
      return;
    }
    const current = items.value[idx]!;
    items.value[idx] = {
      ...current,
      status: p.status,
      kind: p.kind,
      discarded_as: p.discarded_as,
      failure: p.failure,
      // El motivo legible solo lo trae el detalle; un estado nuevo deja el viejo obsoleto.
      discard_reason: p.status === current.status ? current.discard_reason : null,
      failure_message: p.status === current.status ? current.failure_message : null,
      failure_retriable: p.status === current.status ? current.failure_retriable : null,
    };
  }

  /** Refleja en el listado el documento que acaba de devolver una acción. */
  function applyDetail(d: DocumentDetail) {
    const summary: DocumentSummary = {
      id: d.id,
      filename: d.filename,
      status: d.status,
      kind: d.kind,
      uploaded_at: d.uploaded_at,
      approved_at: d.approved_at,
      discarded_as: d.discarded_as,
      discard_reason: d.discard_reason,
      failure: d.failure,
      failure_message: d.failure_message,
      failure_retriable: d.failure_retriable,
      review_reason_count: d.review_reason_count,
    };
    const idx = items.value.findIndex((i) => i.id === d.id);
    const matches = filter.value.length === 0 || filter.value.includes(d.status);
    if (idx === -1) {
      if (matches && loaded.value) void load();
    } else if (matches) items.value[idx] = summary;
    else items.value.splice(idx, 1);
  }

  async function act(
    run: () => Promise<ApiResult<DocumentDetail>>,
  ): Promise<ApiResult<DocumentDetail>> {
    const r = await run();
    if (r.ok) applyDetail(r.data);
    else if (r.status === 401) useSessionStore().clear();
    return r;
  }

  /** 409 `aprobacion-bloqueada`: el resultado trae `pendingReasons`; se reintenta con `acknowledged`. */
  const approve = (id: string, body: ApproveBody = {}) => act(() => approveDocument(id, body));
  const exclude = (id: string) => act(() => excludeDocument(id));
  const reopen = (id: string) => act(() => reopenDocument(id));
  const retry = (id: string) => act(() => retryDocument(id));
  const reclassify = (id: string, kind: DocumentKind) => act(() => reclassifyDocument(id, kind));

  function handleEvent(ev: SseEvent): "ready" | null {
    switch (ev.event) {
      case "ready":
        void load();
        return "ready";
      case "resync":
        void load();
        return null;
      case "document": {
        const p = parseProgress(ev.data);
        if (p) applyProgress(p);
        return null;
      }
      default:
        return null;
    }
  }

  function sleep(ms: number, signal: AbortSignal): Promise<void> {
    return new Promise((resolve) => {
      const timer = setTimeout(resolve, ms);
      signal.addEventListener(
        "abort",
        () => {
          clearTimeout(timer);
          resolve();
        },
        { once: true },
      );
    });
  }

  /**
   * Mantiene abierto el SSE de progreso. El servidor cierra el flujo cada 10 minutos y un corte
   * de red también lo cierra: en los dos casos se reconecta (con espera creciente si no llega
   * `ready`). Cada conexión empieza con `ready`, que relee el listado y cubre lo perdido.
   */
  async function connect() {
    users++;
    if (running) return;
    running = true;
    const controller = new AbortController();
    abort = controller;
    let delay = RECONNECT_BASE_MS;
    while (!controller.signal.aborted) {
      let gotReady = false;
      try {
        const r = await openDocumentEvents(controller.signal);
        if (r.ok) {
          connected.value = true;
          for await (const ev of readSse(r.data)) {
            if (handleEvent(ev) === "ready") {
              gotReady = true;
              lost.value = false;
              delay = RECONNECT_BASE_MS;
            }
          }
        } else if (r.status === 401) {
          useSessionStore().clear();
          break;
        }
      } catch {
        // Corte de red o abort: se decide abajo.
      }
      connected.value = false;
      if (controller.signal.aborted) break;
      lost.value = true;
      if (!gotReady) {
        await sleep(delay, controller.signal);
        delay = Math.min(delay * 2, RECONNECT_MAX_MS);
      }
    }
    if (abort === controller) {
      abort = null;
      running = false;
    }
  }

  function disconnect() {
    users = Math.max(0, users - 1);
    if (users > 0) return;
    stop();
  }

  function stop() {
    users = 0;
    abort?.abort();
    abort = null;
    running = false;
    connected.value = false;
    lost.value = false;
  }

  function reset() {
    stop();
    listSeq++;
    items.value = [];
    nextCursor.value = null;
    filter.value = [];
    loading.value = false;
    loadingMore.value = false;
    loaded.value = false;
    problem.value = null;
  }

  // Al cerrar la sesión (o caducar) no queda nada de la cuenta en memoria ni conexión abierta.
  const session = useSessionStore();
  watch(
    () => session.user,
    (user) => {
      if (!user) reset();
    },
  );

  return {
    items,
    nextCursor,
    filter,
    loading,
    loadingMore,
    loaded,
    problem,
    connected,
    lost,
    load,
    loadMore,
    setFilter,
    applyDetail,
    approve,
    exclude,
    reopen,
    retry,
    reclassify,
    connect,
    disconnect,
    reset,
  };
});
