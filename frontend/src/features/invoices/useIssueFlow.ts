// Emitir desde un editor (docs/08 §9): lo que comparten el borrador de una factura y el de una
// rectificativa. `useIssue` habla con el servidor; aquí van la lista de lo que falta, adónde lleva
// cada «Completar» de las partes y qué pasa al emitir.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import type { CustomerField } from "@/features/customers/CustomerSheet.vue";
import type { Invoice } from "./api";
import { useIssue } from "./useIssue";

export function useIssueFlow(options: {
  invoice: () => Invoice;
  /** La factura ha cambiado en otro sitio: no se ha emitido. */
  onConflict: () => void;
  /** Ya emitida: no queda nada que guardar antes de salir del editor. */
  onIssued: () => void;
  refresh: () => void;
}) {
  const { t } = useI18n();
  const router = useRouter();
  const issue = useIssue(() => options.invoice().id);
  /** La hoja del cliente, abierta en el campo que falta. */
  const customerSheet = ref<{ focus?: CustomerField } | null>(null);

  const missingItems = computed(() =>
    (issue.phase.value === "missing" ? (issue.summary.value?.missing ?? []) : []).map((key) => ({
      key,
      label: t(`invoices.missing.${key}`),
    })),
  );
  const backHere = computed(
    () => router.resolve({ name: "invoice", params: { id: options.invoice().id } }).fullPath,
  );

  async function open(issued: Invoice, query: Record<string, string> = {}) {
    options.onIssued();
    await router.push({ name: "invoice", params: { id: issued.id }, query });
    options.refresh();
  }

  async function confirmIssue() {
    const outcome = await issue.confirm();
    if (!outcome) return;
    if ("conflict" in outcome) options.onConflict();
    else await open(outcome.issued, { emitida: "1" });
  }

  async function checkAgain() {
    const outcome = await issue.check();
    if (outcome && "issued" in outcome) await open(outcome.issued);
  }

  /** «Completar» un dato del profesional o del cliente; `false` si es de la propia factura. */
  async function completeParty(key: string): Promise<boolean> {
    switch (key) {
      case "issuer_name":
      case "issuer_tax_id":
      case "issuer_address":
        await router.push({ name: "profile", query: { campo: key, volver: backHere.value } });
        return true;
      case "recipient_tax_id":
        customerSheet.value = { focus: "taxId" };
        return true;
      case "recipient_address":
        customerSheet.value = { focus: "address" };
        return true;
      default:
        return false;
    }
  }

  return { issue, customerSheet, missingItems, backHere, confirmIssue, checkAgain, completeParty };
}
