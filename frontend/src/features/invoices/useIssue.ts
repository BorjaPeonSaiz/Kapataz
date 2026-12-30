// Emitir un borrador (docs/08 §9, CA-FA-20 a 25). Lo que se confirma lo da el servidor
// (`issue-summary`) y se manda tal cual al emitir: si algo ha cambiado (número, fecha, exceso),
// el servidor no emite y devuelve el resumen nuevo. Con la red caída a mitad no se dice que haya
// fallado: se comprueba la factura antes de ofrecer emitir otra vez.
import { computed, ref, shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import { suggestInstall } from "@/features/pwa/install";
import { useQuotesStore } from "@/stores/quotes";
import { getInvoice, getIssueSummary, issueInvoice, type Invoice, type IssueSummary } from "./api";

export type IssuePhase =
  "idle" | "loading" | "missing" | "sheet" | "issuing" | "checking" | "unknown";
export type IssueOutcome = { issued: Invoice } | { conflict: true } | null;

// Fallos con su propio mensaje en la hoja. El de espacio cambiado también: el aviso de la página
// queda debajo de la hoja (R8-F-05).
const SAID_BY_SERVER = new Set<string>([
  PROBLEM.issueOnlyInDemo,
  PROBLEM.subscriptionInactive,
  PROBLEM.spaceChanged,
]);

export function useIssue(invoiceId: () => string) {
  const { t } = useI18n();
  const store = useQuotesStore();
  const phase = ref<IssuePhase>("idle");
  /** Se está emitiendo o no se sabe si se emitió: puede que ya no sea un borrador. */
  const maybeIssued = computed(() => ["issuing", "checking", "unknown"].includes(phase.value));
  const summary = shallowRef<IssueSummary | null>(null);
  const accepted = ref(false);
  /** El resumen ha cambiado con la hoja abierta: `number` si es otro número. */
  const changed = ref<"number" | "data" | null>(null);
  const error = ref("");

  async function review(): Promise<void> {
    phase.value = "loading";
    error.value = "";
    changed.value = null;
    const r = store.observe(await getIssueSummary(invoiceId()));
    if (!r.ok) {
      phase.value = "idle";
      error.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
      return;
    }
    summary.value = r.data;
    accepted.value = false;
    phase.value = r.data.missing.length || r.data.series_clash ? "missing" : "sheet";
  }

  function cancel() {
    if (phase.value === "issuing" || phase.value === "checking") return;
    phase.value = "idle";
    changed.value = null;
  }

  /** Emite lo que se ve en la hoja. Un segundo toque mientras tanto no hace nada (CA-FA-25). */
  async function confirm(): Promise<IssueOutcome> {
    const shown = summary.value;
    if (phase.value !== "sheet" || !shown?.issuer || !shown.recipient) return null;
    if (shown.pending_excess && !accepted.value) return null;
    phase.value = "issuing";
    error.value = "";
    const r = await issueInvoice(invoiceId(), {
      lock_version: shown.lock_version,
      number: shown.number,
      issue_date: shown.issue_date,
      // También el vencimiento y las partes: si cambian en otra pestaña, no se emite.
      due_date: shown.due_date,
      issuer: shown.issuer,
      recipient: shown.recipient,
      accepted_excess: shown.pending_excess && accepted.value ? shown.pending_excess.excess : null,
    });
    if (r.ok) {
      phase.value = "idle";
      suggestInstall();
      return { issued: r.data };
    }
    store.observe(r);
    if (r.summary) {
      changed.value = r.summary.number !== shown.number ? "number" : "data";
      summary.value = r.summary;
      accepted.value = false;
      phase.value = r.summary.missing.length || r.summary.series_clash ? "missing" : "sheet";
      return null;
    }
    if (r.type === PROBLEM.invoiceModified) {
      phase.value = "idle";
      return { conflict: true };
    }
    if (r.type === PROBLEM.missingIssueData || r.type === PROBLEM.seriesUnavailable) {
      await review();
      return null;
    }
    // Sin respuesta clara no se dice que no se haya emitido: ya emitida (otra pestaña, o un primer
    // intento que sí llegó) o una pasarela que corta sin decir nada (502, 503, 504).
    if (r.offline || r.type === PROBLEM.invoiceIssuedImmutable || (r.status >= 500 && !r.type)) {
      return check();
    }
    phase.value = "sheet";
    error.value = SAID_BY_SERVER.has(r.type ?? "")
      ? t(problemMessageKey(r))
      : t("invoices.issue.failed");
    return null;
  }

  /** ¿Se emitió? Se lee la factura: emitida, su ficha; borrador, la hoja otra vez. */
  async function check(): Promise<IssueOutcome> {
    phase.value = "checking";
    error.value = "";
    const r = store.observe(await getInvoice(invoiceId()));
    if (!r.ok) {
      phase.value = "unknown";
      return null;
    }
    if (r.data.status === "issued") {
      phase.value = "idle";
      return { issued: r.data };
    }
    await review();
    return null;
  }

  return { phase, maybeIssued, summary, accepted, changed, error, review, cancel, confirm, check };
}
