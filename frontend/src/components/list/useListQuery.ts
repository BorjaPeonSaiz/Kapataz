// Filtro y búsqueda de un listado, que viven en la URL (`?estado=…&q=…`): se comparten, vuelven con
// el botón atrás y sobreviven a recargar. La búsqueda espera a que se deje de escribir.
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

const SEARCH_DELAY_MS = 400;

export function useListQuery<F extends string>(options: {
  isFilter: (value: unknown) => value is F | "all";
  /** Al abrir y cada vez que cambian el filtro o la búsqueda. */
  load: (filter: F | "all", q: string) => void;
}) {
  type Filter = F | "all";
  const route = useRoute();
  const router = useRouter();

  const filter = computed<Filter>(() => {
    const value = route.query.estado;
    return options.isFilter(value) ? value : "all";
  });
  const query = computed(() => (typeof route.query.q === "string" ? route.query.q : ""));
  /** Lo escrito en el buscador, que aún puede no estar en la URL. */
  const search = ref(query.value);
  /** Por qué puede estar vacío el listado. */
  const emptyKind = computed(() => {
    if (query.value) return "search";
    return filter.value !== "all" ? "filter" : "none";
  });
  let timer: ReturnType<typeof setTimeout> | undefined;

  function go(next: { estado?: Filter; q?: string }) {
    const estado = next.estado ?? filter.value;
    const q = (next.q ?? query.value).trim();
    void router.replace({
      query: { ...(estado !== "all" ? { estado } : {}), ...(q ? { q } : {}) },
    });
  }
  const setFilter = (estado: Filter) => go({ estado });

  function applySearch() {
    clearTimeout(timer);
    go({ q: search.value });
  }
  function clearSearch() {
    search.value = "";
    applySearch();
  }

  watch(search, () => {
    clearTimeout(timer);
    if (search.value.trim() === query.value) return;
    timer = setTimeout(applySearch, SEARCH_DELAY_MS);
  });
  onBeforeUnmount(() => clearTimeout(timer));

  const reload = () => options.load(filter.value, query.value);
  watch(
    () => [filter.value, query.value] as const,
    ([, q]) => {
      // La URL guarda el texto sin espacios sobrantes: devolverlo tal cual borraría el que se acaba
      // de escribir entre dos palabras.
      if (search.value.trim() !== q) search.value = q;
      reload();
    },
    { immediate: true },
  );

  return { filter, query, search, emptyKind, setFilter, applySearch, clearSearch, reload };
}
