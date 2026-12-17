// Elegir un cliente con un combobox (docs/08 §8.1): se busca mientras se escribe y, si el nombre
// no está, se ofrece crearlo. El cliente nuevo no se crea hasta `resolve()`, para no dejar
// clientes sueltos si la persona abandona (como en docs/07 §5.1). Lo usan el alta de una factura
// suelta y «Cambiar de cliente» en su borrador.
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import type { ComboOption } from "@/components/base/ComboBox.vue";
import { problemMessageKey } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";
import { createCustomer, searchCustomers, type CustomerSummary } from "./api";

const NEW_ID = "__new__";
const SEARCH_DELAY_MS = 250;

export type ChosenCustomer = { id: string; name: string };

export function useCustomerChoice() {
  const { t } = useI18n();
  const quotes = useQuotesStore();

  const text = ref("");
  const results = ref<CustomerSummary[]>([]);
  // Cliente existente elegido (o ya creado en un intento anterior).
  const chosen = ref<ChosenCustomer | null>(null);
  // Nombre de un cliente nuevo: se crea en `resolve()`.
  const pendingNew = ref<string | null>(null);
  const error = ref("");
  let timer: ReturnType<typeof setTimeout> | undefined;
  let seq = 0;

  watch(text, (value) => {
    // Escribir otra cosa deshace la elección anterior.
    if (chosen.value && value !== chosen.value.name) chosen.value = null;
    if (pendingNew.value !== null && value.trim() !== pendingNew.value) pendingNew.value = null;
    error.value = "";
    clearTimeout(timer);
    timer = setTimeout(() => void search(value.trim()), SEARCH_DELAY_MS);
  });
  onBeforeUnmount(() => clearTimeout(timer));
  void search("");

  async function search(q: string) {
    const mine = ++seq;
    const r = quotes.observe(await searchCustomers(q));
    if (mine === seq && r.ok) results.value = r.data.items;
  }

  const options = computed<ComboOption[]>(() => {
    const name = text.value.trim();
    const list: ComboOption[] = results.value.map((c) => ({ id: c.id, label: c.name }));
    const exact = results.value.some((c) => c.name.toLowerCase() === name.toLowerCase());
    if (name && !exact) {
      list.push({ id: NEW_ID, label: t("invoices.create.customerNewNamed", { name }) });
    }
    return list;
  });
  const resultsLabel = computed(() =>
    t("invoices.create.customerResults", { count: options.value.length }, options.value.length),
  );

  function select(option: ComboOption) {
    error.value = "";
    if (option.id === NEW_ID) {
      pendingNew.value = text.value.trim();
      chosen.value = null;
      return;
    }
    chosen.value = { id: option.id, name: option.label };
    pendingNew.value = null;
    text.value = option.label;
  }

  const hasCustomer = computed(() => chosen.value !== null || pendingNew.value !== null);

  /** El cliente elegido, creándolo si es nuevo. `null` (con `error`) si falta o no se pudo crear. */
  async function resolve(): Promise<ChosenCustomer | null> {
    if (!hasCustomer.value) {
      error.value = t("invoices.create.customerRequired");
      return null;
    }
    if (!chosen.value && pendingNew.value !== null) {
      const c = quotes.observe(await createCustomer({ name: pendingNew.value }));
      if (!c.ok) {
        error.value = t(problemMessageKey(c));
        return null;
      }
      // Si lo siguiente falla, un reintento reutiliza este cliente.
      chosen.value = { id: c.data.id, name: c.data.name };
      pendingNew.value = null;
    }
    return chosen.value;
  }

  return { text, options, resultsLabel, chosen, pendingNew, error, hasCustomer, select, resolve };
}
