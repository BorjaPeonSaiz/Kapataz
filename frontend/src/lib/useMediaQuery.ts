import { onBeforeUnmount, onMounted, ref } from "vue";

/** Verdadero mientras se cumple la consulta de medios; sin `matchMedia` (pruebas), falso. */
export function useMediaQuery(query: string) {
  const matches = ref(false);
  let list: MediaQueryList | null = null;
  const update = () => {
    matches.value = list?.matches ?? false;
  };
  onMounted(() => {
    if (typeof window.matchMedia !== "function") return;
    list = window.matchMedia(query);
    update();
    list.addEventListener("change", update);
  });
  onBeforeUnmount(() => list?.removeEventListener("change", update));
  return matches;
}
