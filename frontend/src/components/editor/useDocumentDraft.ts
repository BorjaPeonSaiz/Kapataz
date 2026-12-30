// Borrador con líneas que se guarda solo (docs/07 §5.2 a §5.8, docs/08 §8.2). Lo usan el
// presupuesto y la factura; cada uno pone qué manda, qué vuelca y qué conflictos tiene.
//
// - Se guarda al salir de cada campo y a los 800 ms de dejar de escribir. «Guardar» no es
//   necesario para no perder nada: solo adelanta el guardado.
// - El servidor devuelve importes y totales; aquí nunca se calculan (RN-02). Mientras llegan, la
//   pantalla los atenúa.
// - Con un conflicto 409 el borrador pasa a solo lectura y deja de guardar.
// - Sin conexión: se conserva en pantalla y se reintenta solo, al volver la red y cada cierto
//   tiempo, porque un corte puntual no siempre dispara el evento `online`.
import {
  computed,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  shallowRef,
  watch,
  type ComputedRef,
} from "vue";
import { useI18n } from "vue-i18n";
import { problemMessageKey } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import { useQuotesStore } from "@/stores/quotes";

export const AUTOSAVE_MS = 800;
export const RETRY_MS = [5_000, 15_000, 30_000, 60_000] as const;

export type SaveState =
  "saved" | "saving" | "unsaved" | "offline" | "error" | "invalid" | "conflict";

/** Un intento de guardar, ya preparado con lo que hay en el formulario. */
export type SaveAttempt<D> = {
  send: () => Promise<ApiResult<D>>;
  /** Vuelca la respuesta. `complete`: no se ha seguido escribiendo mientras se guardaba. */
  saved: (data: D, complete: boolean) => void;
  /** No llegó a guardarse: devuelve al formulario lo que el intento hubiera gastado. */
  failed?: () => void;
};

export type DraftOptions<L, D, C extends string> = {
  /** El formulario reactivo: cualquier cambio cuenta como una edición de la persona. */
  form: { lines: L[] };
  errors: ComputedRef<ReadonlyMap<string, unknown>>;
  emptyLine: () => L;
  attempt: () => SaveAttempt<D>;
  /** Qué conflicto es un problema del servidor; `null` si no lo es. */
  conflictOf: (type: string | undefined) => C | null;
  conflictTitle: () => string;
  /** Texto de «Guardado», si dice algo más. */
  savedText?: () => string;
  /** El total que se anuncia al cambiar, y cómo se dice. */
  total: () => string;
  totalText: (total: string) => string;
  /** Espera antes de guardar una línea quitada, para que «Deshacer» la recupere entera. */
  removeDelay?: number;
};

export function useDocumentDraft<
  L extends { key: string; description: string },
  D,
  C extends string,
>(options: DraftOptions<L, D, C>) {
  const { form, errors } = options;
  const { t } = useI18n();
  const store = useQuotesStore();

  const saveState = ref<SaveState>("saved");
  const saveErrorKey = ref("");
  const conflict = shallowRef<C | null>(null);
  const announcement = ref("");
  const removed = shallowRef<{ line: L; index: number } | null>(null);
  // Qué errores se enseñan: los de campos ya abandonados, o todos tras un intento de guardar.
  const touched = reactive(new Set<string>());
  const attempted = ref(false);
  const reloading = ref(false);
  const dirty = ref(false);

  let revision = 0; // sube con cada edición de la persona
  let applying = false; // true mientras se vuelcan datos del servidor en el formulario
  let removing = false; // true mientras se quita una línea (no debe descartar el «Deshacer»)
  let inflight: Promise<boolean> | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let retryTimer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0; // intentos seguidos sin conexión
  let lastAnnounced = options.total();

  const readonly = computed(() => conflict.value !== null);
  const calculating = computed(() => saveState.value === "saving" || saveState.value === "unsaved");
  /** Los importes en pantalla no son los de lo escrito: se atenúan aunque no se esté guardando. */
  const stale = computed(() => dirty.value || calculating.value);
  const statusText = computed(() => {
    if (saveState.value === "conflict") return options.conflictTitle();
    if (saveState.value === "saved" && options.savedText) return options.savedText();
    return t(`quotes.editor.save.${saveState.value}`);
  });

  /** Por qué está parado el guardado; vacío si no lo está. */
  const problem = computed(() => {
    if (saveState.value === "error") return `${statusText.value} ${t(saveErrorKey.value)}`;
    return ["offline", "invalid", "conflict"].includes(saveState.value) ? statusText.value : "";
  });

  /** Si ya toca enseñar el error de un campo. */
  const shown = (key: string) => attempted.value || touched.has(key);
  /** Un campo abandonado: desde ahora se enseña su error. Las líneas pasan su clave y el campo. */
  function touch(key: string, field?: string) {
    touched.add(field ? `${key}:${field}` : key);
  }

  /** Cambia el formulario sin que cuente como una edición de la persona. */
  function quietly(change: () => void) {
    applying = true;
    try {
      change();
    } finally {
      applying = false;
    }
  }

  // --- Guardado -----------------------------------------------------------------------

  function markDirty() {
    if (applying || readonly.value) return;
    dirty.value = true;
    revision++;
    if (removed.value && !removing) removed.value = null;
    if (["saved", "error", "invalid"].includes(saveState.value)) saveState.value = "unsaved";
    schedule(AUTOSAVE_MS);
  }

  watch(form, markDirty, { deep: true, flush: "sync" });

  function schedule(delay: number) {
    clearTimeout(timer);
    if (readonly.value || saveState.value === "offline") return;
    timer = setTimeout(() => void save(), delay);
  }

  /** Salida de un campo: guarda ya (sin esperar a los 800 ms). */
  function commit() {
    if (dirty.value && !readonly.value) schedule(0);
  }

  /** Guardado explícito («Guardar»): enseña todos los errores y no deja nada para después. */
  async function saveNow(): Promise<boolean> {
    attempted.value = true;
    const saved = await flush();
    // En una línea que se añada después, los errores esperan otra vez a salir de cada campo.
    if (saved) attempted.value = false;
    return saved;
  }

  /** Guarda otra vez aunque no haya cambios, para que el servidor ponga al día lo que calcula. */
  async function resave(): Promise<boolean> {
    if (readonly.value) return false;
    dirty.value = true;
    revision++;
    return flush();
  }

  /** Espera al guardado en curso y no lanza otro: lo que sigue va a descartar lo escrito. */
  async function settle() {
    clearTimeout(timer);
    await inflight;
    clearTimeout(timer);
  }

  /** Guarda lo pendiente antes de salir; devuelve si ya no queda nada sin guardar. */
  async function flush(): Promise<boolean> {
    clearTimeout(timer);
    for (let i = 0; i < 3 && dirty.value; i++) {
      await save();
      if (readonly.value || ["offline", "error", "invalid"].includes(saveState.value)) break;
    }
    return !dirty.value;
  }

  function save(): Promise<boolean> {
    clearTimeout(timer);
    clearTimeout(retryTimer);
    if (inflight) return inflight; // al terminar, quien guarda comprueba si hay más
    inflight = run().finally(() => {
      inflight = null;
    });
    return inflight;
  }

  async function run(): Promise<boolean> {
    if (readonly.value) return false;
    if (!dirty.value) return true;
    if (errors.value.size > 0) {
      saveState.value = "invalid";
      return false;
    }
    saveState.value = "saving";
    saveErrorKey.value = "";
    const sent = revision;
    const attempt = options.attempt();
    const result = store.observe(await attempt.send());

    if (result.ok) {
      const complete = revision === sent;
      attempt.saved(result.data, complete);
      failures = 0;
      if (complete) {
        dirty.value = false;
        attempted.value = false;
        saveState.value = "saved";
        announceTotal();
      } else {
        // Se ha seguido escribiendo mientras se guardaba: otra vuelta enseguida.
        saveState.value = "unsaved";
        schedule(0);
      }
      return complete;
    }
    attempt.failed?.();
    const clash = options.conflictOf(result.type);
    if (clash) {
      setConflict(clash);
    } else if (result.offline) {
      saveState.value = "offline";
      if (failures === 0) announcement.value = t("quotes.editor.save.offline");
      const delay = RETRY_MS[Math.min(failures, RETRY_MS.length - 1)];
      failures++;
      retryTimer = setTimeout(resume, delay);
    } else {
      saveErrorKey.value = problemMessageKey(result);
      saveState.value = "error";
    }
    return false;
  }

  function announceTotal() {
    const total = options.total();
    if (total === lastAnnounced) return;
    lastAnnounced = total;
    announcement.value = options.totalText(total);
  }

  function retry() {
    if (saveState.value === "offline") saveState.value = "unsaved";
    void saveNow();
  }

  /** Vuelve a intentarlo sin que lo pida nadie: no enseña errores de campos a medio escribir. */
  function resume() {
    if (saveState.value !== "offline") return;
    saveState.value = "unsaved";
    void save();
  }

  // --- Conflicto y recarga ---------------------------------------------------------------

  function setConflict(value: C) {
    conflict.value = value;
    saveState.value = "conflict";
  }

  /** Vuelve a leer el documento; `null` si no se puede, con el motivo en `saveErrorKey`. */
  async function reread(get: () => Promise<ApiResult<D>>): Promise<D | null> {
    reloading.value = true;
    saveErrorKey.value = "";
    const r = store.observe(await get());
    reloading.value = false;
    if (r.ok) return r.data;
    saveErrorKey.value = r.offline ? "errors.network" : problemMessageKey(r);
    return null;
  }

  /** Empieza de nuevo con lo que `fill` pone en el formulario: nada sin guardar ni errores. */
  function reset(fill: () => void) {
    clearTimeout(timer);
    clearTimeout(retryTimer);
    quietly(fill);
    dirty.value = false;
    conflict.value = null;
    saveState.value = "saved";
    attempted.value = false;
    touched.clear();
    lastAnnounced = options.total();
  }

  // --- Líneas ---------------------------------------------------------------------------

  function addLine(): string {
    const line = options.emptyLine();
    form.lines.push(line);
    return line.key;
  }

  /** Quita la línea sin hoja; el «Deshacer» dura hasta la siguiente edición. */
  function removeLine(key: string): { next: string | null } {
    const index = form.lines.findIndex((l) => l.key === key);
    if (index < 0) return { next: null };
    removing = true;
    try {
      const [line] = form.lines.splice(index, 1);
      if (line) removed.value = { line, index };
    } finally {
      removing = false;
    }
    schedule(options.removeDelay ?? 0);
    return { next: form.lines[index]?.key ?? null };
  }

  function undoRemove() {
    const r = removed.value;
    if (!r) return;
    form.lines.splice(Math.min(r.index, form.lines.length), 0, r.line);
    removed.value = null;
    commit();
  }

  function moveLine(key: string, delta: -1 | 1) {
    const i = form.lines.findIndex((l) => l.key === key);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= form.lines.length) return;
    const [line] = form.lines.splice(i, 1);
    if (line) form.lines.splice(j, 0, line);
    commit();
  }

  onMounted(() => window.addEventListener("online", resume));
  onBeforeUnmount(() => {
    clearTimeout(timer);
    clearTimeout(retryTimer);
    window.removeEventListener("online", resume);
  });

  return {
    saveState,
    saveErrorKey,
    statusText,
    problem,
    announcement,
    calculating,
    stale,
    dirty,
    conflict,
    readonly,
    reloading,
    removed,
    attempted,
    shown,
    touch,
    quietly,
    commit,
    saveNow,
    resave,
    settle,
    flush,
    retry,
    setConflict,
    reread,
    reset,
    addLine,
    removeLine,
    undoRemove,
    moveLine,
  };
}
