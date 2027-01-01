import { ref, watch } from "vue";
import { defineStore, storeToRefs } from "pinia";
import { PROBLEM } from "@/api/problem";
import { readSse, type SseEvent } from "@/lib/sse";
import {
  listAllDocuments,
  listDocuments,
  openDocumentEvents,
  approveDocument,
  deleteDocument,
  excludeDocument,
  getDocument,
  reclassifyDocument,
  reopenDocument,
  retryDocument,
  type ApiResult,
  type ApproveBody,
  type DocumentDetail,
  type DocumentFilter,
  type DocumentKind,
  type DocumentProgress,
  type DocumentStatus,
  type DocumentSummary,
} from "@/features/documents/api";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";

export type DocumentsProblem = "offline" | "server" | null;

/** Un documento del lote en curso: lo que hace falta para el progreso, sin depender del filtro. */
export type BatchEntry = { status: DocumentStatus; failure: DocumentProgress["failure"] };
/** Un documento fallido por la IA (no disponible o límite agotado). */
export type AiFailure = { failure: "ai_unavailable" | "ai_limit_reached"; retriable: boolean };

const isAiFailure = (f: DocumentProgress["failure"]): f is AiFailure["failure"] =>
  f === "ai_unavailable" || f === "ai_limit_reached";
const IN_PROGRESS = new Set<DocumentStatus>(["uploaded", "read"]);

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
  const filter = ref<DocumentFilter>({});
  const loading = ref(false);
  const loadingMore = ref(false);
  const loaded = ref(false);
  const problem = ref<DocumentsProblem>(null);
  const connected = ref(false);
  // Se perdió un flujo que ya estaba abierto: la pantalla avisa de que puede estar desfasada.
  const lost = ref(false);
  // RN-12: la última respuesta dijo `suscripcion-inactiva`; la UI pasa a solo lectura.
  const session = useSessionStore();
  // Es de toda la cuenta (RN-12): la misma marca que presupuestos, facturas y compras.
  const { readOnly } = storeToRefs(useQuotesStore());
  // Lote en curso (id → estado) y fallos de IA. Se alimentan del SSE, que trae todos los
  // documentos de la cuenta con cualquier filtro, y de dos lecturas al entrar (`syncBatch`).
  const batch = ref<Record<string, BatchEntry>>({});
  const aiFailures = ref<Record<string, AiFailure>>({});
  let watchingBatch = false;
  // Fotos hechas en otra pantalla, de camino a la hoja de Documentos (docs/10 §9). Solo en memoria.
  let photosInTransit: { files: File[]; owner?: string } = { files: [] };

  let listSeq = 0;
  let latestLoad: Promise<void> = Promise.resolve();
  let abort: AbortController | null = null;
  let running = false;
  // Vistas que usan el flujo (lista y revisión): el último en irse lo cierra.
  let users = 0;

  /** Relee la primera página con el filtro actual. Una respuesta vieja no pisa a una nueva. */
  function load(): Promise<void> {
    latestLoad = fetchFirstPage();
    return latestLoad;
  }
  async function fetchFirstPage() {
    const seq = ++listSeq;
    loading.value = true;
    problem.value = null;
    try {
      const r = await listDocuments(filter.value);
      if (seq !== listSeq) return;
      if (r.ok) {
        items.value = r.data.items;
        nextCursor.value = r.data.next_cursor;
        loaded.value = true;
      } else problem.value = "server";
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
      const r = await listDocuments({ ...filter.value, cursor: nextCursor.value });
      if (seq !== listSeq) return;
      if (r.ok) {
        const known = new Set(items.value.map((d) => d.id));
        items.value.push(...r.data.items.filter((d) => !known.has(d.id)));
        nextCursor.value = r.data.next_cursor;
      } else problem.value = "server";
    } catch {
      if (seq === listSeq) problem.value = "offline";
    } finally {
      loadingMore.value = false;
    }
  }

  /** Acaba con la lista al día: si otra lectura (la del SSE) releva a la suya, espera a esa. */
  async function setFilter(next: DocumentFilter) {
    filter.value = { ...next };
    let waited = load();
    await waited;
    while (waited !== latestLoad) {
      waited = latestLoad;
      await waited;
    }
    // Los del filtro anterior no pueden quedarse bajo el nuevo.
    if (problem.value) {
      items.value = [];
      nextCursor.value = null;
    }
  }
  const matchesFilter = (d: Pick<DocumentSummary, "status" | "kind">) => {
    const { status, kind } = filter.value;
    if (status?.length && !status.includes(d.status)) return false;
    return !kind?.length || (d.kind !== null && kind.includes(d.kind));
  };

  function handOverPhotos(files: File[]) {
    photosInTransit = { files, owner: session.user?.user_id };
  }
  /** Las fotos que esperan, una sola vez, y solo para quien las hizo (S9b-31). */
  function takePhotos(): File[] {
    const { files, owner } = photosInTransit;
    photosInTransit = { files: [] };
    return owner === session.user?.user_id ? files : [];
  }

  /** Añade al lote los ids recién subidos. Si el lote anterior ya terminó, empieza uno nuevo. */
  function trackBatch(ids: string[]) {
    const finished = Object.values(batch.value).every((e) => !IN_PROGRESS.has(e.status));
    const next: Record<string, BatchEntry> = finished ? {} : { ...batch.value };
    for (const id of ids) next[id] = { status: "uploaded", failure: null };
    batch.value = next;
    for (const id of ids) delete aiFailures.value[id];
  }

  async function syncFailures() {
    const r = await listAllDocuments(["failed"]);
    if (!r.ok) return;
    const next: Record<string, AiFailure> = {};
    for (const d of r.data.items) {
      if (isAiFailure(d.failure)) {
        next[d.id] = { failure: d.failure, retriable: !!d.failure_retriable };
      }
    }
    aiFailures.value = next;
  }

  /**
   * Al entrar en la lista: el lote son los documentos `uploaded` o `read` (la API admite varios
   * `status`) y los avisos de IA salen de los `failed`, sea cual sea el filtro de la pantalla.
   */
  async function syncBatch() {
    watchingBatch = true;
    try {
      const [running] = await Promise.all([listAllDocuments(["uploaded", "read"]), syncFailures()]);
      if (!running.ok) return;
      const next = { ...batch.value };
      for (const d of running.data.items) next[d.id] = { status: d.status, failure: d.failure };
      batch.value = next;
    } catch {
      // Sin red: el SSE y el siguiente `ready` lo completan.
    }
  }

  function trackProgress(p: DocumentProgress) {
    if (batch.value[p.id]) batch.value[p.id] = { status: p.status, failure: p.failure };
    if (p.status === "failed" && isAiFailure(p.failure)) {
      const known = aiFailures.value[p.id];
      aiFailures.value[p.id] = { failure: p.failure, retriable: known?.retriable ?? true };
      // El evento no dice si se puede reintentar: se confirma con la lista de fallidos.
      if (!known) void syncFailures().catch(() => undefined);
    } else delete aiFailures.value[p.id];
  }

  /**
   * Relee un documento del listado. No se relee la página: quien ha pulsado «Ver más» perdería las
   * siguientes. Si mientras tanto ha cambiado, o se ha releído el listado, no lo pisa.
   */
  async function refresh(id: string, status: DocumentStatus) {
    const seq = listSeq;
    try {
      const r = await getDocument(id);
      if (seq !== listSeq || items.value.find((d) => d.id === id)?.status !== status) return;
      if (r.ok) applyDetail(r.data);
      else problem.value = "server";
    } catch {
      // Sin red: al reconectar, el SSE relee el listado.
    }
  }

  function applyProgress(p: DocumentProgress) {
    trackProgress(p);
    const idx = items.value.findIndex((d) => d.id === p.id);
    const matches = matchesFilter(p);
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
    // El resumen y si se puede confirmar no vienen en el evento.
    if (p.status !== current.status && (p.status === "ready" || p.status === "needs_review")) {
      void refresh(p.id, p.status);
    }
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
      quick_confirm: p.status === current.status && current.quick_confirm,
    };
  }

  /** Refleja en el listado el documento que acaba de devolver una acción. */
  function applyDetail(d: DocumentDetail) {
    const summary: DocumentSummary = {
      id: d.id,
      filename: d.filename,
      status: d.status,
      origin: d.origin,
      kind: d.kind,
      uploaded_at: d.uploaded_at,
      approved_at: d.approved_at,
      discarded_as: d.discarded_as,
      discard_reason: d.discard_reason,
      failure: d.failure,
      failure_message: d.failure_message,
      failure_retriable: d.failure_retriable,
      review_reason_count: d.review_reason_count,
      card: d.card,
      quick_confirm: d.quick_confirm,
    };
    const idx = items.value.findIndex((i) => i.id === d.id);
    const matches = matchesFilter(d);
    if (idx === -1) {
      if (matches && loaded.value) void load();
    } else if (matches) items.value[idx] = summary;
    else items.value.splice(idx, 1);
  }

  async function act<T>(
    run: () => Promise<ApiResult<T>>,
    apply: (data: T) => void,
  ): Promise<ApiResult<T>> {
    const r = await run();
    if (r.ok) apply(r.data);
    else if (r.type === PROBLEM.subscriptionInactive) readOnly.value = true;
    return r;
  }

  /** Quita de memoria un documento borrado; el SSE no avisa de los borrados. */
  function forget(id: string) {
    items.value = items.value.filter((d) => d.id !== id);
    delete batch.value[id];
    delete aiFailures.value[id];
  }

  /** 409 `aprobacion-bloqueada`: el resultado trae `pendingReasons`; se reintenta con `acknowledged`. */
  const approve = (id: string, body: ApproveBody = {}) =>
    act(() => approveDocument(id, body), applyDetail);
  const exclude = (id: string) => act(() => excludeDocument(id), applyDetail);
  const remove = (id: string) =>
    act(
      () => deleteDocument(id),
      () => forget(id),
    );
  const reopen = (id: string) => act(() => reopenDocument(id), applyDetail);
  const retry = (id: string) => act(() => retryDocument(id), applyDetail);
  const reclassify = (id: string, kind: DocumentKind) =>
    act(() => reclassifyDocument(id, kind), applyDetail);

  function handleEvent(ev: SseEvent): "ready" | null {
    switch (ev.event) {
      case "ready":
        void load();
        if (watchingBatch) void syncBatch();
        return "ready";
      case "resync":
        void load();
        if (watchingBatch) void syncBatch();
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
        } else if (r.status === 401) break;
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
    filter.value = {};
    loading.value = false;
    loadingMore.value = false;
    loaded.value = false;
    problem.value = null;
    readOnly.value = false;
    batch.value = {};
    aiFailures.value = {};
    photosInTransit = { files: [] };
    watchingBatch = false;
  }

  // Al cerrar la sesión (o caducar) no queda nada de la cuenta en memoria ni conexión abierta.
  watch(
    () => session.user?.user_id,
    (_, before) => {
      if (before) reset();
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
    readOnly,
    batch,
    aiFailures,
    handOverPhotos,
    takePhotos,
    trackBatch,
    syncBatch,
    load,
    loadMore,
    setFilter,
    applyDetail,
    approve,
    exclude,
    remove,
    reopen,
    retry,
    reclassify,
    connect,
    disconnect,
    reset,
  };
});
