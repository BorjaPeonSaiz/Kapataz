import { onBeforeUnmount, ref } from "vue";

/** Algo que no se puede volver a hacer hasta que pasen unos segundos. */
export function useHold() {
  const held = ref(false);
  let timer: ReturnType<typeof setTimeout> | undefined;

  function release() {
    clearTimeout(timer);
    held.value = false;
  }
  function hold(seconds: number) {
    clearTimeout(timer);
    held.value = true;
    timer = setTimeout(release, Math.ceil(seconds) * 1000);
  }
  onBeforeUnmount(release);

  return { held, hold };
}
