// Edición del borrador de un presupuesto (docs/07 §5.2 a §5.8). El guardado automático, los
// reintentos y las líneas son los de `useDocumentDraft`; aquí va lo propio del presupuesto: el
// catálogo, el precio que propone el servidor y «Lo que habías escrito» tras un conflicto.
//
// - 409 `presupuesto-modificado`: el editor pasa a solo lectura, deja de guardar y conserva lo
//   escrito para mostrarlo tras recargar.
// - Una línea quitada tarda unos segundos en borrarse del servidor, para que «Deshacer» la
//   devuelva con su origen del precio.
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM } from "@/api/problem";
import type { MissingItem } from "@/api/result";
import type { LineField } from "@/components/editor/lineForm";
import { useDocumentDraft, type SaveAttempt } from "@/components/editor/useDocumentDraft";
import { isBlank, toInput } from "@/lib/decimal";
import { formatMoney, formatTime } from "@/lib/format";
import { getQuote, saveQuoteDraft, type Quote } from "./api";
import {
  draftBody,
  emptyLine,
  formErrors,
  formFromVersion,
  proposalMark,
  type DraftForm,
  type LineForm,
} from "./draftForm";

export { AUTOSAVE_MS, RETRY_MS } from "@/components/editor/useDocumentDraft";
export const UNDO_MS = 5000;
const CLOCK_MS = 30_000;

export type Conflict = "modified" | "locked";
export type LostItem = { field: string; value: string };

type Snapshot = {
  scalars: Record<string, string>;
  lines: Map<string, Record<string, string>>;
};

export function useQuoteDraft(initial: Quote, carried: LostItem[] = []) {
  const { t } = useI18n();

  const quote = shallowRef<Quote>(initial);
  const form = reactive<DraftForm>(formFromVersion(initial.current_version));
  const savedAt = ref<Date | null>(null);
  const now = ref(Date.now());
  const lost = ref<LostItem[]>(carried);
  let clock: ReturnType<typeof setInterval> | undefined;
  let baseline = snapshot(form);

  // --- Lectura de lo que ve la pantalla -------------------------------------------------

  const version = computed(() => quote.value.current_version);
  const totals = computed(() => version.value.totals);
  const missing = computed<MissingItem[]>(() => version.value.missing_send_data);
  const errors = computed(() => formErrors(form));

  const { shown, quietly, reread, reset, setConflict, ...draft } = useDocumentDraft<
    LineForm,
    Quote,
    Conflict
  >({
    form,
    errors,
    emptyLine,
    attempt,
    conflictOf: (type) =>
      type === PROBLEM.quoteModified
        ? "modified"
        : type === PROBLEM.quoteNotEditable
          ? "locked"
          : null,
    conflictTitle: () => t("quotes.conflict.title"),
    savedText,
    total: () => totals.value.total ?? totals.value.base,
    totalText: (total) =>
      totals.value.vat_status === "pending"
        ? `${t("quotes.totals.totalNoVat")} ${formatMoney(total)}`
        : t("quotes.totals.announce", { amount: formatMoney(total) }),
    removeDelay: UNDO_MS,
  });
  const { commit, dirty, readonly } = draft;

  /** Con la hora solo si ha pasado más de un minuto desde el último guardado. */
  function savedText(): string {
    const at = savedAt.value;
    return at && now.value - at.getTime() > 60_000
      ? t("quotes.editor.save.savedAt", { time: formatTime(at) })
      : t("quotes.editor.save.saved");
  }

  function fieldError(key: string, field: LineField): string {
    const code = errors.value.get(`line:${key}:${field}`);
    if (!code || !shown(`${key}:${field}`)) return "";
    return t(`quotes.lines.error.${code}`);
  }
  function validityMessage(): string {
    return errors.value.has("validityDays") && shown("validityDays")
      ? t("quotes.editor.valid.error")
      : "";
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

  function attempt(): SaveAttempt<Quote> {
    detachGoneLines();
    const { body, keys } = draftBody(form);
    const links = new Map(form.lines.map((l) => [l.key, linkOf(l)]));
    const asked = takeProposals();
    const written = snapshot(form);
    return {
      send: () =>
        saveQuoteDraft(quote.value.id, { ...body, lock_version: quote.value.lock_version }),
      saved(next, complete) {
        applyServer(next, keys, asked, links, written);
        savedAt.value = new Date();
        baseline = complete ? snapshot(form) : written;
      },
      // El siguiente intento vuelve a pedir esos precios.
      failed: () => restoreProposals(asked),
    };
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
    quietly(() => {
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
    });
  }

  /** Con qué está enlazada una línea: su id en el servidor o el concepto del catálogo que cita. */
  const linkOf = (l: LineForm) => `${l.id ?? ""}|${l.catalogItemId ?? ""}`;

  /**
   * Una línea quitada, guardada así y devuelta con «Deshacer» ya no existe en el servidor: va como
   * nueva. Si su precio salía del catálogo, lo vuelve a citar; si no, conserva el precio escrito.
   */
  function detachGoneLines() {
    const known = new Set(version.value.lines.map((l) => l.id));
    quietly(() => {
      for (const line of form.lines) {
        if (line.id === null || known.has(line.id)) continue;
        const origin = line.replaced?.price_source ?? line.priceSource;
        line.id = null;
        line.catalogItemId = origin.kind === "catalog" ? origin.reference_id : null;
      }
    });
  }

  /** Las líneas que piden precio en este guardado, con su concepto; la petición se gasta. */
  function takeProposals(): Map<string, string> {
    const asked = new Map<string, string>();
    quietly(() => {
      for (const line of form.lines) {
        if (!line.useProposal) continue;
        if (isBlank(line.unitPrice)) asked.set(line.key, proposalMark(line));
        line.useProposal = false;
      }
    });
    return asked;
  }

  function restoreProposals(asked: Map<string, string>) {
    quietly(() => {
      for (const line of form.lines) if (asked.has(line.key)) line.useProposal = true;
    });
  }

  // --- Conflicto -----------------------------------------------------------------------

  /** «Cargar lo último»: conserva lo escrito sin guardar, recarga y lo deja a la vista. */
  async function reload(): Promise<boolean> {
    const mine = dirty.value ? unsavedChanges() : [];
    const next = await reread(() => getQuote(quote.value.id));
    if (!next) return false;
    apply(next);
    if (mine.length) lost.value = mine;
    // En el otro sitio no solo se cambió: se envió. Lo que se acaba de cargar ya no se edita.
    if (next.current_version.state !== "draft") setConflict("locked");
    return true;
  }

  function apply(next: Quote) {
    reset(() => {
      quote.value = next;
      Object.assign(form, formFromVersion(next.current_version));
    });
    baseline = snapshot(form);
  }

  // --- Catálogo y precio propuesto ------------------------------------------------------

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
    clock = setInterval(() => (now.value = Date.now()), CLOCK_MS);
  });
  onBeforeUnmount(() => clearInterval(clock));

  return {
    ...draft,
    quote,
    version,
    totals,
    missing,
    form,
    errors,
    lost,
    fieldError,
    validityMessage,
    reload,
    apply,
    requestProposal,
    applyCatalog,
    linkToCatalog,
  };
}
