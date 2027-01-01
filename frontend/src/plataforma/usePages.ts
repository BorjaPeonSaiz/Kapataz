// Un listado de la zona por páginas: la primera y «Ver más». Una respuesta vieja no pisa a otra.
// No usa `useCursorList`: depende del almacén de presupuestos y de los recuentos de sus filtros.
import { ref, shallowRef } from "vue";
import { failedState, type ApiResult } from "@/api/result";

type Page<T> = { items: T[]; next_cursor: string | null };

export function usePages<T>(fetchPage: (cursor?: string) => Promise<ApiResult<Page<T>>>) {
  const items = shallowRef<T[] | null>(null);
  const next = ref<string | null>(null);
  const state = ref<"loading" | "offline" | "error">("loading");
  const loadingMore = ref(false);
  const moreFailed = ref(false);
  let seq = 0;

  async function load() {
    const mine = ++seq;
    items.value = null;
    state.value = "loading";
    loadingMore.value = moreFailed.value = false;
    const r = await fetchPage();
    if (mine !== seq) return;
    if (!r.ok) {
      state.value = failedState(r);
      return;
    }
    items.value = r.data.items;
    next.value = r.data.next_cursor;
  }

  async function more() {
    if (!next.value || loadingMore.value) return;
    const mine = seq;
    loadingMore.value = true;
    moreFailed.value = false;
    const r = await fetchPage(next.value);
    if (mine !== seq) return;
    loadingMore.value = false;
    moreFailed.value = !r.ok;
    if (!r.ok) return;
    items.value = [...(items.value ?? []), ...r.data.items];
    next.value = r.data.next_cursor;
  }

  /** Cambia una fila en su sitio, sin volver a la primera página. */
  function replace(old: T, item: T) {
    items.value = items.value?.map((i) => (i === old ? item : i)) ?? null;
  }

  return { items, next, state, loadingMore, moreFailed, load, more, replace };
}
