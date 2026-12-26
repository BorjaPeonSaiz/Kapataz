// Fases de una obra en el borrador (docs/08 §8.3). En la final, si lo hecho es menos que lo
// facturado, el primario es «Preparar rectificativa»; si es igual, «Dar la obra por facturada»
// (CA-FA-31). Si la obra tiene otro borrador, se enlaza (CA-FA-32).
import { computed, onMounted, ref, type Ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import type { ApiFailure } from "@/api/result";
import { useQuotesStore } from "@/stores/quotes";
import { closeQuoteBilling, correctOverbilling, getQuoteBilling, type QuoteBilling } from "./api";
import type { InvoiceDraft } from "./useInvoiceDraft";

export function useInvoicePhase(
  draft: InvoiceDraft,
  options: {
    /** Compartido con el resto de acciones del editor: solo hay una en curso. */
    busy: Ref<boolean>;
    actionError: Ref<string>;
    /** El borrador ya no hay que guardarlo antes de salir. */
    onDone: () => void;
  },
) {
  const { t } = useI18n();
  const router = useRouter();
  const store = useQuotesStore();
  const { busy, actionError, onDone } = options;

  const siblings = ref<QuoteBilling["invoices"]>([]);
  const outcome = computed(() => draft.invoice.value.final?.outcome ?? null);
  const action = computed(() => {
    if (store.readOnly || draft.readonly.value) return null;
    if (outcome.value === "overbilled") return "correct";
    return outcome.value === "settled" ? "close" : null;
  });

  onMounted(async () => {
    const { id, quote } = draft.invoice.value;
    if (!quote) return;
    const r = await getQuoteBilling(quote.id);
    if (r.ok) {
      siblings.value = r.data.invoices.filter((i) => i.status === "draft" && i.id !== id);
    }
  });

  function fail(r: ApiFailure & { reason?: string }) {
    store.observe(r);
    if (r.type === PROBLEM.invoiceModified) {
      draft.setConflict("modified");
    } else if (r.reason) {
      actionError.value =
        r.type === PROBLEM.correctionUnavailable
          ? t(`invoices.correct.reason.${r.reason}`)
          : t(`invoices.billing.reason.${r.reason}`);
    } else {
      actionError.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    }
  }

  /** Guarda y ejecuta. Ocupado ya durante el guardado: un segundo toque no repite (R8-F-08). */
  async function exclusively(run: () => Promise<void>) {
    if (busy.value) return;
    actionError.value = "";
    busy.value = true;
    try {
      if (await draft.flush()) await run();
    } finally {
      busy.value = false;
    }
  }

  /** Facturado de más: las rectificativas, una por tipo de IVA, en vez de la final (RN-F-12). */
  const prepareCorrection = () =>
    exclusively(async () => {
      const { id, lock_version } = draft.invoice.value;
      const r = await correctOverbilling(id, lock_version);
      if (!r.ok) return fail(r);
      const first = r.data.items[0];
      if (!first) return;
      onDone();
      await router.push({ name: "invoice", params: { id: first.id } });
    });

  /** Lo hecho es justo lo facturado: el presupuesto pasa a facturado sin emitir nada (E3). */
  const closeBilling = () =>
    exclusively(async () => {
      const quote = draft.invoice.value.quote;
      if (!quote) return;
      const send = () =>
        closeQuoteBilling(quote.id, {
          final_draft_id: draft.invoice.value.id,
          lock_version: draft.invoice.value.lock_version,
        });
      let r = await send();
      // Una rectificativa emitida después cambia lo que resta: se guarda otra vez y se repite.
      if (!r.ok && r.reason === "prior_invoices_changed" && (await draft.resave())) {
        if (outcome.value === "settled") r = await send();
      }
      if (!r.ok) return fail(r);
      onDone();
      await router.push({ name: "quote-billing", params: { id: quote.id } });
    });

  return { siblings, action, prepareCorrection, closeBilling };
}
