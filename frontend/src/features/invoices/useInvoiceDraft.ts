// Edición de un borrador de factura con guardado automático (docs/08 §8.2, mismo comportamiento
// que docs/07 §5.2 a §5.8). Se copia lo mínimo de `useQuoteDraft` en vez de compartirlo: el de
// presupuestos lleva además el catálogo y la propuesta de precios, y extraerlo cambiaría su
// comportamiento (docs/08 §15).
//
// - Se guarda al salir de cada campo y a los 800 ms de dejar de escribir.
// - El servidor devuelve importes, totales, avisos y lo que falta; aquí nunca se calculan (RN-02).
// - 409 `factura-modificada`: pasa a solo lectura y deja de guardar. 409
//   `factura-emitida-inmutable`: ya se emitió en otro sitio.
// - Sin conexión: se conserva en pantalla y se reintenta solo.
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import { toInput } from "@/lib/decimal";
import { formatMoney } from "@/lib/format";
import { useQuotesStore } from "@/stores/quotes";
import { getInvoice, saveInvoiceDraft, type Invoice } from "./api";
import {
  draftBody,
  emptyLine,
  formErrors,
  formFromInvoice,
  type ErrorKey,
  type InvoiceForm,
  type LineField,
  type LineForm,
  type ScalarField,
} from "./invoiceForm";

export const AUTOSAVE_MS = 800;
export const RETRY_MS = [5_000, 15_000, 30_000, 60_000] as const;

export type SaveState =
  "saved" | "saving" | "unsaved" | "offline" | "error" | "invalid" | "conflict";
export type Conflict = "modified" | "issued" | null;

export function useInvoiceDraft(initial: Invoice) {
  const { t } = useI18n();
  const store = useQuotesStore();

  const invoice = shallowRef<Invoice>(initial);
  const form = reactive<InvoiceForm>(formFromInvoice(initial));
  const saveState = ref<SaveState>("saved");
  const saveErrorKey = ref("");
  const conflict = ref<Conflict>(null);
  const announcement = ref("");
  const removed = ref<{ line: LineForm; index: number } | null>(null);
  const touched = reactive(new Set<string>());
  const attempted = ref(false);
  const reloading = ref(false);
  const dirty = ref(false);

  let revision = 0;
  let applying = false;
  let removing = false;
  let inflight: Promise<boolean> | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let retryTimer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;
  let lastAnnounced = initial.totals.total ?? initial.totals.base;

  const totals = computed(() => invoice.value.totals);
  const errors = computed(() => formErrors(form));
  const readonly = computed(() => conflict.value !== null);
  const calculating = computed(() => saveState.value === "saving" || saveState.value === "unsaved");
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
        return t("invoices.editor.conflict.title");
      default:
        return t("quotes.editor.save.saved");
    }
  });

  const shown = (key: string) => attempted.value || touched.has(key);

  function lineError(key: string, field: LineField): string {
    const code = errors.value.get(`line:${key}:${field}` as ErrorKey);
    if (!code || !shown(`${key}:${field}`)) return "";
    return code === "price"
      ? t("invoices.editor.lines.priceError")
      : t(`quotes.lines.error.${code}`);
  }

  function scalarError(field: ScalarField): string {
    const code = errors.value.get(field);
    if (!code || !shown(field)) return "";
    if (field === "grossAmount") return t("invoices.editor.advance.error");
    if (field === "withholding") return t("invoices.editor.withholding.error");
    if (field === "guarantee") return t("invoices.editor.guarantee.error");
    return t("invoices.editor.dateError");
  }

  function touch(key: string, field?: string) {
    touched.add(field ? `${key}:${field}` : key);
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

  function commit() {
    if (dirty.value && !readonly.value) schedule(0);
  }

  async function saveNow(): Promise<boolean> {
    clearTimeout(timer);
    attempted.value = true;
    return save();
  }

  /** Guarda otra vez aunque no haya cambios: el servidor pone al día las restas de la final. */
  async function resave(): Promise<boolean> {
    if (readonly.value) return false;
    dirty.value = true;
    revision++;
    return flush();
  }

  /** Espera al guardado en curso sin lanzar otro. */
  async function settle() {
    clearTimeout(timer);
    await inflight;
    clearTimeout(timer);
  }

  /** Guarda lo pendiente; devuelve si ya no queda nada sin guardar. */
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
    if (inflight) return inflight;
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
    const { body, keys } = draftBody(invoice.value, form);
    const result = store.observe(
      await saveInvoiceDraft(invoice.value.id, {
        ...body,
        lock_version: invoice.value.lock_version,
      }),
    );

    if (result.ok) {
      applyServer(result.data, keys);
      failures = 0;
      if (revision === sent) {
        dirty.value = false;
        saveState.value = "saved";
        announceTotal();
      } else {
        saveState.value = "unsaved";
        schedule(0);
      }
      return revision === sent;
    }
    if (result.type === PROBLEM.invoiceModified) {
      conflict.value = "modified";
      saveState.value = "conflict";
    } else if (result.type === PROBLEM.invoiceIssuedImmutable) {
      conflict.value = "issued";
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

  /** Vuelca lo que decide el servidor: importes de línea y su origen. */
  function applyServer(next: Invoice, keys: string[]) {
    invoice.value = next;
    applying = true;
    try {
      next.lines
        .filter((l) => l.origin !== "prior_invoice")
        .forEach((serverLine, i) => {
          const line = form.lines.find((l) => l.key === keys[i]);
          if (!line) return;
          line.amount = serverLine.amount;
          // En un anticipo, la cantidad y el precio de su línea salen de lo cobrado.
          if (form.advance) {
            line.quantity = toInput(serverLine.quantity);
            line.unitPrice = toInput(serverLine.unit_price, 2);
          }
          line.origin = serverLine.origin;
          line.quoteLineId = serverLine.quote_line_id;
        });
    } finally {
      applying = false;
    }
  }

  function announceTotal() {
    const total = totals.value.total ?? totals.value.base;
    if (total === lastAnnounced) return;
    lastAnnounced = total;
    announcement.value = t("invoices.totals.announce", { amount: formatMoney(total) });
  }

  function retry() {
    if (saveState.value === "offline") saveState.value = "unsaved";
    void saveNow();
  }

  function resume() {
    if (saveState.value !== "offline") return;
    saveState.value = "unsaved";
    void save();
  }

  // --- Conflicto -----------------------------------------------------------------------

  /** «Cargar lo último»: vuelve a leer la factura. */
  async function reload(): Promise<Invoice | null> {
    reloading.value = true;
    saveErrorKey.value = "";
    const r = store.observe(await getInvoice(invoice.value.id));
    reloading.value = false;
    if (!r.ok) {
      saveErrorKey.value = r.offline ? "errors.network" : problemMessageKey(r);
      return null;
    }
    if (r.data.status === "draft") apply(r.data);
    else conflict.value = "issued";
    return r.data;
  }

  function apply(next: Invoice) {
    clearTimeout(timer);
    clearTimeout(retryTimer);
    applying = true;
    try {
      invoice.value = next;
      Object.assign(form, formFromInvoice(next));
    } finally {
      applying = false;
    }
    dirty.value = false;
    conflict.value = null;
    saveState.value = "saved";
    attempted.value = false;
    touched.clear();
    lastAnnounced = next.totals.total ?? next.totals.base;
  }

  // --- Líneas ---------------------------------------------------------------------------

  function addLine(): string {
    const line = emptyLine();
    form.lines.push(line);
    return line.key;
  }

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
    commit();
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
    invoice,
    totals,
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
    removed,
    attempted,
    lineError,
    scalarError,
    touch,
    commit,
    saveNow,
    resave,
    settle,
    flush,
    retry,
    reload,
    apply,
    addLine,
    removeLine,
    undoRemove,
    moveLine,
  };
}
