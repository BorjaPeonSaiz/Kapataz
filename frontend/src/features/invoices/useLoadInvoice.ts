// Carga de una factura con sus estados: cargando, lista, no encontrada (404) y error. Una
// respuesta vieja no pisa a una nueva.
import { ref } from "vue";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";
import { getInvoice, type Invoice } from "./api";

export type LoadState = "loading" | "ready" | "notFound" | "error" | "offline";

export function useLoadInvoice() {
  const store = useQuotesStore();
  const invoice = ref<Invoice | null>(null);
  const state = ref<LoadState>("loading");
  let seq = 0;

  async function load(id: string, quiet = false) {
    const mine = ++seq;
    if (!quiet) state.value = "loading";
    const r = store.observe(await getInvoice(id));
    if (mine !== seq) return;
    if (!r.ok) {
      if (quiet) return;
      state.value = r.offline
        ? "offline"
        : r.type === PROBLEM.invoiceNotFound || r.status === 404
          ? "notFound"
          : "error";
      return;
    }
    invoice.value = r.data;
    state.value = "ready";
  }

  return { invoice, state, load };
}
