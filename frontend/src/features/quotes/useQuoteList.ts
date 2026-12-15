// Estado del listado de presupuestos (docs/07 §4): primera página, «Ver más» por cursor y los
// recuentos por estado que calcula el servidor. Una respuesta vieja nunca pisa a una nueva.
import { computed, ref } from "vue";
import { listQuotes, type QuoteCounts, type QuoteSummary } from "./api";
import { FILTER_STATUSES, type FilterKey } from "./status";
import { useQuotesStore } from "@/stores/quotes";

export type ListProblem = "offline" | "server" | null;

export function useQuoteList() {
  const quotes = useQuotesStore();
  const items = ref<QuoteSummary[]>([]);
  const counts = ref<QuoteCounts | null>(null);
  const nextCursor = ref<string | null>(null);
  const loading = ref(false);
  const loadingMore = ref(false);
  const loaded = ref(false);
  const problem = ref<ListProblem>(null);
  let seq = 0;
  let current: { filter: FilterKey; q: string } = { filter: "all", q: "" };

  /** Cuántos presupuestos hay con cada filtro (con la búsqueda y sin el filtro de estado). */
  const filterCounts = computed<Record<FilterKey, number> | null>(() => {
    const c = counts.value;
    if (!c) return null;
    const invoiced = c.partially_invoiced + c.invoiced;
    return {
      all: c.draft + c.sent + c.accepted + c.rejected + c.expired + invoiced,
      draft: c.draft,
      sent: c.sent,
      accepted: c.accepted,
      rejected: c.rejected,
      expired: c.expired,
      invoiced,
    };
  });

  async function load(filter: FilterKey, q: string) {
    current = { filter, q };
    const mine = ++seq;
    loading.value = true;
    loadingMore.value = false;
    problem.value = null;
    const r = quotes.observe(await listQuotes({ status: FILTER_STATUSES[filter], q }));
    if (mine !== seq) return;
    loading.value = false;
    if (r.ok) {
      items.value = r.data.items;
      nextCursor.value = r.data.next_cursor;
      counts.value = r.data.counts;
      loaded.value = true;
    } else {
      problem.value = r.offline ? "offline" : "server";
    }
  }

  async function more() {
    if (!nextCursor.value || loadingMore.value || loading.value) return;
    const mine = seq;
    loadingMore.value = true;
    const r = quotes.observe(
      await listQuotes({
        status: FILTER_STATUSES[current.filter],
        q: current.q,
        cursor: nextCursor.value,
      }),
    );
    if (mine !== seq) return;
    loadingMore.value = false;
    if (r.ok) {
      items.value = [...items.value, ...r.data.items];
      nextCursor.value = r.data.next_cursor;
      counts.value = r.data.counts;
    } else {
      problem.value = r.offline ? "offline" : "server";
    }
  }

  return {
    items,
    counts,
    filterCounts,
    nextCursor,
    loading,
    loadingMore,
    loaded,
    problem,
    load,
    more,
  };
}
