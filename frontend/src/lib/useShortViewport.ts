import { onBeforeUnmount, onMounted, ref } from "vue";

/** Verdadero con el teclado abierto (altura útil menor que `limit` px): sobra espacio para avisos. */
export function useShortViewport(limit = 420) {
  const short = ref(false);

  function measure() {
    const height = window.visualViewport?.height ?? window.innerHeight;
    short.value = height < limit;
  }

  onMounted(() => {
    measure();
    (window.visualViewport ?? window).addEventListener("resize", measure);
  });
  onBeforeUnmount(() => (window.visualViewport ?? window).removeEventListener("resize", measure));

  return short;
}
