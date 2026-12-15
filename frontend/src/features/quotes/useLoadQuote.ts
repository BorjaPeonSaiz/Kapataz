// Carga de un presupuesto con sus estados: cargando, listo, no encontrado (404) y error. Una
// respuesta vieja no pisa a una nueva (cambio rápido de presupuesto).
import { ref } from "vue";
import { PROBLEM } from "@/api/problem";
import { useQuotesStore } from "@/stores/quotes";
import { getQuote, getQuoteVersion, type Quote, type QuoteVersion } from "./api";

export type LoadState = "loading" | "ready" | "notFound" | "error" | "offline";

export function useLoadQuote() {
  const quotes = useQuotesStore();
  const quote = ref<Quote | null>(null);
  const version = ref<QuoteVersion | null>(null);
  const state = ref<LoadState>("loading");
  let seq = 0;

  /** Con `n`, además la versión pedida (la actual ya viene en el presupuesto). */
  async function load(id: string, n?: number) {
    const mine = ++seq;
    state.value = "loading";
    const r = quotes.observe(await getQuote(id));
    if (mine !== seq) return;
    if (!r.ok) {
      state.value = r.offline
        ? "offline"
        : r.type === PROBLEM.quoteNotFound || r.status === 404
          ? "notFound"
          : "error";
      return;
    }
    quote.value = r.data;
    version.value = r.data.current_version;
    if (n !== undefined && n !== r.data.current_version.version) {
      const v = quotes.observe(await getQuoteVersion(id, n));
      if (mine !== seq) return;
      if (!v.ok) {
        state.value = v.offline ? "offline" : v.status === 404 ? "notFound" : "error";
        return;
      }
      version.value = v.data;
    }
    state.value = "ready";
  }

  return { quote, version, state, load };
}
