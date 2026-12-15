// Edición de un borrador con guardado automático (docs/07 §5.2 a §5.8).
//
// - Se guarda al salir de cada campo y a los 800 ms de dejar de escribir; no hay botón «Guardar».
// - El servidor devuelve importes de línea y totales; aquí nunca se calculan (RN-02). Mientras
//   llegan, la pantalla los atenúa («Calculando…»).
// - 409 `presupuesto-modificado`: el editor pasa a solo lectura, deja de guardar y conserva lo
//   escrito para mostrarlo tras recargar («Lo que habías escrito»).
// - Sin conexión: se conserva en pantalla y se reintenta solo, al volver la red y cada cierto
//   tiempo, porque un corte puntual no siempre dispara el evento `online`.
// - Una línea quitada tarda unos segundos en borrarse del servidor, para que «Deshacer» la
//   devuelva con su origen del precio.
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import type { MissingItem } from "@/api/result";
import { formatMoney, formatTime } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { getQuote, saveQuoteDraft, type Quote } from "./api";
import {
  draftBody,
  emptyLine,
  formErrors,
  formFromVersion,
  proposalMark,
  type DraftForm,
  type ErrorKey,
  type LineField,
  type LineForm,
} from "./draftForm";
import { isBlank, toInput } from "@/lib/decimal";

export const AUTOSAVE_MS = 800;
export const UNDO_MS = 5000;
export const RETRY_MS = [5_000, 15_000, 30_000, 60_000] as const;
const CLOCK_MS = 30_000;

export type SaveState =
  "saved" | "saving" | "unsaved" | "offline" | "error" | "invalid" | "conflict";
export type Conflict = "modified" | "locked" | null;
export type LostItem = { field: string; value: string };

type Snapshot = {
  scalars: Record<string, string>;
  lines: Map<string, Record<string, string>>;
};

export function useQuoteDraft(initial: Quote, carried: LostItem[] = []) {
  const { t } = useI18n();
  const quotes = useQuotesStore();

  const quote = shallowRef<Quote>(initial);
  const form = reactive<DraftForm>(formFromVersion(initial.current_version));
  const saveState = ref<SaveState>("saved");
  const saveErrorKey = ref("");
  const savedAt = ref<Date | null>(null);
  const now = ref(Date.now());
  const conflict = ref<Conflict>(null);
  const lost = ref<LostItem[]>(carried);
  const announcement = ref("");
  const removed = ref<{ line: LineForm; index: number } | null>(null);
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
  let clock: ReturnType<typeof setInterval> | undefined;
  let lastAnnounced = initial.current_version.totals.total ?? initial.current_version.totals.base;
  let baseline = snapshot(form);

  // --- Lectura de lo que ve la pantalla -------------------------------------------------

  const version = computed(() => quote.value.current_version);
  const totals = computed(() => version.value.totals);
  const missing = computed<MissingItem[]>(() => version.value.missing_send_data);
  const errors = computed(() => formErrors(form));
  const readonly = computed(() => conflict.value !== null);
  const calculating = computed(() => saveState.value === "saving" || saveState.value === "unsaved");
  /** Los importes en pantalla no son los de lo escrito: se atenúan aunque no se esté guardando. */
  const stale = computed(() => dirty.value || calculating.value);
  const statusText = computed(() => {
    switch (saveState.value) {
      case "saving":
        return t("quotes.editor.save.saving");
      case "unsaved":
        return t("quotes.editor.save.unsaved");
      case "offline":
        return t("quotes.editor.save.offline");
      case "error":
        return t("quotes.editor.save.error");
      case "invalid":
        return t("quotes.editor.save.invalid");
      case "conflict":
        return t("quotes.conflict.title");
      default: {
        const at = savedAt.value;
        // Con la hora solo si ha pasado más de un minuto desde el último guardado.
        return at && now.value - at.getTime() > 60_000
          ? t("quotes.editor.save.savedAt", { time: formatTime(at) })
          : t("quotes.editor.save.saved");
      }
    }
  });

  function fieldError(key: string, field: LineField): string {
    const code = errors.value.get(`line:${key}:${field}` as ErrorKey);
    if (!code || !(attempted.value || touched.has(`${key}:${field}`))) return "";
    return t(`quotes.lines.error.${code}`);
  }
  function validityMessage(): string {
    if (!errors.value.has("validityDays") || !(attempted.value || touched.has("validityDays")))
      return "";
    return t("quotes.editor.valid.error");
  }
  /** Un campo abandonado: desde ahora se enseña su error. Las líneas pasan su clave y el campo. */
  function touch(key: string, field?: string) {
    touched.add(field ? `${key}:${field}` : key);
  }

  // --- Instantánea para «Lo que habías escrito» ------------------------------------------

  function snapshot(f: DraftForm): Snapshot {
    const lines = new Map<string, Record<string, string>>();
    for (const l of f.lines) {
      lines.set(l.key, {
        description: l.description,
        quantity: l.quantity,
        unit: l.unit,
        unitPrice: l.unitPrice,
        discount: l.discount,
        isMaterial: String(l.isMaterial),
        outsideWorks: String(l.outsideWorks),
      });
    }
    return {
      scalars: {
        subject: f.subject,
        recipientType: f.recipientType ?? "",
        dwelling: f.dwelling === null ? "" : String(f.dwelling),
        validityDays: f.validityDays,
        conditions: f.conditions,
      },
      lines,
    };
  }

  /** Lo que la persona escribió y no llegó a guardarse. */
  function unsavedChanges(): LostItem[] {
    const out: LostItem[] = [];
    const now_ = snapshot(form);
    const scalarLabels: Record<string, string> = {
      subject: t("quotes.editor.subject"),
      recipientType: t("quotes.editor.recipient.legend"),
      dwelling: t("quotes.editor.dwelling.legend"),
      validityDays: t("quotes.editor.valid.label"),
      conditions: t("quotes.editor.notes"),
    };
    for (const [name, value] of Object.entries(now_.scalars)) {
      if (value !== baseline.scalars[name]) {
        out.push({ field: scalarLabels[name] ?? name, value: scalarValue(name, value) });
      }
    }
    const lineLabels: Record<string, string> = {
      description: t("quotes.lines.concept"),
      quantity: t("quotes.lines.quantity"),
      unit: t("quotes.lines.unit"),
      unitPrice: t("quotes.lines.price"),
      discount: t("quotes.lines.discount"),
      isMaterial: t("quotes.lines.material"),
      outsideWorks: t("quotes.lines.outside"),
    };
    for (const [key, fields] of now_.lines) {
      const before = baseline.lines.get(key);
      const concept = (fields.description ?? "").trim() || t("quotes.lines.untitled");
      for (const [name, value] of Object.entries(fields)) {
        if (before && before[name] === value) continue;
        if (!before && isBlank(value)) continue;
        out.push({
          field: t("quotes.conflict.fieldOf", { label: lineLabels[name] ?? name, concept }),
          value: lineValue(name, value),
        });
      }
    }
    return out;
  }
  const yesNo = (v: string) =>
    v === "true" ? t("quotes.editor.dwelling.yes") : t("quotes.editor.dwelling.no");
  function scalarValue(name: string, value: string): string {
    if (name === "dwelling") return value === "" ? "—" : yesNo(value);
    if (name === "recipientType") return value ? t(`quotes.editor.recipient.${value}`) : "—";
    return value || "—";
  }
  function lineValue(name: string, value: string): string {
    if (name === "isMaterial" || name === "outsideWorks") return yesNo(value);
    return value || "—";
  }

  // --- Guardado -----------------------------------------------------------------------

  function markDirty() {
    if (applying || readonly.value) return;
    dirty.value = true;
    revision++;
    if (removed.value && !removing) removed.value = null;
    if (
      saveState.value === "saved" ||
      saveState.value === "error" ||
      saveState.value === "invalid"
    ) {
      saveState.value = "unsaved";
    }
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

  /** Guardado explícito («Guardar ahora»): enseña todos los errores. */
  async function saveNow(): Promise<boolean> {
    clearTimeout(timer);
    attempted.value = true;
    return save();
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
      if (readonly.value || saveState.value === "offline" || saveState.value === "error") break;
      if (saveState.value === "invalid") break;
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
    detachGoneLines();
    const { body, keys } = draftBody(form);
    const links = new Map(form.lines.map((l) => [l.key, linkOf(l)]));
    const asked = takeProposals();
    const written = snapshot(form);
    const result = quotes.observe(
      await saveQuoteDraft(quote.value.id, { ...body, lock_version: quote.value.lock_version }),
    );

    if (result.ok) {
      applyServer(result.data, keys, asked, links, written);
      savedAt.value = new Date();
      failures = 0;
      baseline = written;
      if (revision === sent) {
        dirty.value = false;
        baseline = snapshot(form);
        saveState.value = "saved";
        announceTotal();
      } else {
        // Se ha seguido escribiendo mientras se guardaba: otra vuelta enseguida.
        saveState.value = "unsaved";
        schedule(0);
      }
      return revision === sent;
    }
    // No llegó a guardarse: el siguiente intento vuelve a pedir esos precios.
    restoreProposals(asked);
    if (result.type === PROBLEM.quoteModified) {
      conflict.value = "modified";
      saveState.value = "conflict";
    } else if (result.type === PROBLEM.quoteNotEditable) {
      conflict.value = "locked";
      saveState.value = "conflict";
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

  /** Vuelca lo que decide el servidor (ids, importes, origen del precio y totales). */
  function applyServer(
    next: Quote,
    keys: string[],
    asked: Map<string, string>,
    links: Map<string, string>,
    written: Snapshot,
  ) {
    quote.value = next;
    applying = true;
    try {
      next.current_version.lines.forEach((serverLine, i) => {
        const line = form.lines.find((l) => l.key === keys[i]);
        if (!line) return;
        // Se eligió otro concepto del catálogo mientras se guardaba: la respuesta es de la línea
        // anterior, y copiarla borraría la cita (RN-06). La pone el siguiente guardado.
        if (links.get(line.key) !== linkOf(line)) return;
        line.id = serverLine.id;
        line.catalogItemId = null;
        // El precio propuesto, si mientras tanto no se ha escrito otro ni cambiado el concepto.
        if (asked.get(line.key) === proposalMark(line) && isBlank(line.unitPrice)) {
          line.unitPrice = toInput(serverLine.unit_price, 2);
          const fields = written.lines.get(line.key);
          if (fields) fields.unitPrice = line.unitPrice; // lo puso el servidor, no la persona
        }
        line.amount = serverLine.amount;
        line.priceSource = serverLine.price_source;
        line.replaced = serverLine.replaced_proposal;
      });
    } finally {
      applying = false;
    }
  }

  /** Con qué está enlazada una línea: su id en el servidor o el concepto del catálogo que cita. */
  const linkOf = (l: LineForm) => `${l.id ?? ""}|${l.catalogItemId ?? ""}`;

  /**
   * Una línea quitada, guardada así y devuelta con «Deshacer» ya no existe en el servidor: va como
   * nueva. Si su precio salía del catálogo, lo vuelve a citar; si no, conserva el precio escrito.
   */
  function detachGoneLines() {
    const known = new Set(version.value.lines.map((l) => l.id));
    applying = true;
    try {
      for (const line of form.lines) {
        if (line.id === null || known.has(line.id)) continue;
        const origin = line.replaced?.price_source ?? line.priceSource;
        line.id = null;
        line.catalogItemId = origin.kind === "catalog" ? origin.reference_id : null;
      }
    } finally {
      applying = false;
    }
  }

  /** Las líneas que piden precio en este guardado, con su concepto; la petición se gasta. */
  function takeProposals(): Map<string, string> {
    const asked = new Map<string, string>();
    applying = true;
    try {
      for (const line of form.lines) {
        if (!line.useProposal) continue;
        if (isBlank(line.unitPrice)) asked.set(line.key, proposalMark(line));
        line.useProposal = false;
      }
    } finally {
      applying = false;
    }
    return asked;
  }

  function restoreProposals(asked: Map<string, string>) {
    applying = true;
    try {
      for (const line of form.lines) if (asked.has(line.key)) line.useProposal = true;
    } finally {
      applying = false;
    }
  }

  function announceTotal() {
    const total = totals.value.total ?? totals.value.base;
    if (total === lastAnnounced) return;
    lastAnnounced = total;
    const amount = formatMoney(total);
    announcement.value =
      totals.value.vat_status === "pending"
        ? `${t("quotes.totals.totalNoVat")} ${amount}`
        : t("quotes.totals.announce", { amount });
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

  // --- Conflicto -----------------------------------------------------------------------

  /** «Cargar lo último»: conserva lo escrito sin guardar, recarga y lo deja a la vista. */
  async function reload(): Promise<boolean> {
    reloading.value = true;
    saveErrorKey.value = "";
    const mine = dirty.value ? unsavedChanges() : [];
    const r = quotes.observe(await getQuote(quote.value.id));
    reloading.value = false;
    if (!r.ok) {
      saveErrorKey.value = r.offline ? "errors.network" : problemMessageKey(r);
      return false;
    }
    apply(r.data);
    if (mine.length) lost.value = mine;
    // En el otro sitio no solo se cambió: se envió. Lo que se acaba de cargar ya no se edita.
    if (r.data.current_version.state !== "draft") {
      conflict.value = "locked";
      saveState.value = "conflict";
    }
    return true;
  }

  function apply(next: Quote) {
    clearTimeout(timer);
    clearTimeout(retryTimer);
    applying = true;
    try {
      quote.value = next;
      Object.assign(form, formFromVersion(next.current_version));
    } finally {
      applying = false;
    }
    dirty.value = false;
    conflict.value = null;
    saveState.value = "saved";
    baseline = snapshot(form);
    attempted.value = false;
    touched.clear();
    lastAnnounced = next.current_version.totals.total ?? next.current_version.totals.base;
  }

  // --- Líneas ---------------------------------------------------------------------------

  function addLine(): string {
    const line = emptyLine();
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
    schedule(UNDO_MS);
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

  /**
   * Al terminar de escribir el concepto o cambiar la unidad de una línea sin precio, se pide el
   * del servidor (catálogo o mediana del histórico, ADR-023). Nunca al autoguardar a medio
   * escribir: «Punto» no tiene el precio de «Punto de luz». Un precio escrito no se toca, y uno
   * borrado a propósito no vuelve mientras el concepto y la unidad sean los mismos.
   */
  function requestProposal(key: string) {
    const line = form.lines.find((l) => l.key === key);
    if (!line || readonly.value) return;
    if (isBlank(line.description) || !isBlank(line.unitPrice) || line.catalogItemId) return;
    const mark = proposalMark(line);
    if (line.proposedFor === mark) return;
    line.proposedFor = mark;
    line.useProposal = true;
  }

  /** Rellena una línea con un concepto del catálogo; es una línea nueva que cita el concepto. */
  function applyCatalog(
    key: string,
    item: {
      id: string;
      concept: string;
      unit: string;
      reference_price: string | null;
      is_material: boolean;
    },
  ) {
    const line = form.lines.find((l) => l.key === key);
    if (!line) return;
    line.id = null;
    line.catalogItemId = item.id;
    line.useProposal = false;
    line.description = item.concept;
    line.unit = item.unit;
    line.unitPrice = toInput(item.reference_price, 2);
    line.isMaterial = item.is_material;
    line.amount = null;
    commit();
  }

  /** Vuelve la línea «nueva» citando un concepto del catálogo ya creado, sin tocar lo escrito. */
  function linkToCatalog(key: string, itemId: string) {
    const line = form.lines.find((l) => l.key === key);
    if (!line) return;
    line.id = null;
    line.catalogItemId = itemId;
    line.useProposal = false;
    line.amount = null;
    commit();
  }

  onMounted(() => {
    window.addEventListener("online", resume);
    clock = setInterval(() => (now.value = Date.now()), CLOCK_MS);
  });
  onBeforeUnmount(() => {
    clearTimeout(timer);
    clearTimeout(retryTimer);
    clearInterval(clock);
    window.removeEventListener("online", resume);
  });

  return {
    quote,
    version,
    totals,
    missing,
    form,
    errors,
    saveState,
    saveErrorKey,
    statusText,
    announcement,
    calculating,
    stale,
    dirty,
    conflict,
    readonly,
    reloading,
    lost,
    removed,
    attempted,
    fieldError,
    validityMessage,
    touch,
    commit,
    saveNow,
    settle,
    flush,
    retry,
    reload,
    apply,
    addLine,
    removeLine,
    undoRemove,
    moveLine,
    requestProposal,
    applyCatalog,
    linkToCatalog,
  };
}
