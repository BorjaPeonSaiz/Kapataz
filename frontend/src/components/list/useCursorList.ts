// Estado de un listado paginado por cursor (docs/07 §4, docs/08 §7): primera página, «Ver más» y
// lo que el servidor cuenta de todo el listado. Una respuesta vieja nunca pisa a una nueva.
import { computed, ref, shallowRef } from "vue";
import type { ApiResult } from "@/api/result";
import { useQuotesStore } from "@/stores/quotes";

export type ListProblem = "offline" | "server" | null;
type Page<T, C> = { items: T[]; next_cursor: string | null; counts: C };

/** Lo que necesita `ListResults` para pintar un listado. */
export type CursorList<T> = Pick<
  ReturnType<typeof useCursorList<T, unknown, unknown>>,
  "items" | "nextCursor" | "loading" | "loadingMore" | "loaded" | "problem" | "empty" | "more"
>;

export function useCursorList<T, C, P>(
  fetchPage: (params: P, cursor?: string) => Promise<ApiResult<Page<T, C>>>,
) {
  // La marca de solo lectura (RN-12) es de toda la cuenta.
  const store = useQuotesStore();
  const items = shallowRef<T[]>([]);
  const counts = shallowRef<C | null>(null);
  const nextCursor = ref<string | null>(null);
  const loading = ref(false);
  const loadingMore = ref(false);
  const loaded = ref(false);
  const problem = ref<ListProblem>(null);
  let seq = 0;
  let current: P;

  /** Cargado, sin fallos y sin nada que enseñar. */
  const empty = computed(
    () => loaded.value && !loading.value && !problem.value && items.value.length === 0,
  );

  async function load(params: P) {
    current = params;
    const mine = ++seq;
    loading.value = true;
    loadingMore.value = false;
    problem.value = null;
    const r = store.observe(await fetchPage(params));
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
    const r = store.observe(await fetchPage(current, nextCursor.value));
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
    nextCursor,
    loading,
    loadingMore,
    loaded,
    problem,
    empty,
    load,
    more,
  };
}
