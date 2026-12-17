// Estado del listado de facturas (docs/08 §7): primera página, «Ver más» por cursor y los
// recuentos por filtro que calcula el servidor. Una respuesta vieja nunca pisa a una nueva.
import { ref } from "vue";
import { useQuotesStore } from "@/stores/quotes";
import { listInvoices, type InvoiceCounts, type InvoiceSummary, type ListState } from "./api";

export type ListProblem = "offline" | "server" | null;

export function useInvoiceList() {
  // La marca de solo lectura (RN-12) es de toda la cuenta: la comparten presupuestos y facturas.
  const store = useQuotesStore();
  const items = ref<InvoiceSummary[]>([]);
  const counts = ref<InvoiceCounts | null>(null);
  const nextCursor = ref<string | null>(null);
  const loading = ref(false);
  const loadingMore = ref(false);
  const loaded = ref(false);
  const problem = ref<ListProblem>(null);
  let seq = 0;
  let current: { state: ListState; q: string } = { state: "all", q: "" };

  async function load(state: ListState, q: string) {
    current = { state, q };
    const mine = ++seq;
    loading.value = true;
    loadingMore.value = false;
    problem.value = null;
    const r = store.observe(await listInvoices({ state, q }));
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
    const r = store.observe(await listInvoices({ ...current, cursor: nextCursor.value }));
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

  return { items, counts, nextCursor, loading, loadingMore, loaded, problem, load, more };
}
