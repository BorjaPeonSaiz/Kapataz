// Lo que se perdería al recargar la página y ninguna guarda de salida protege (RF-MO-04): el
// mensaje a medio escribir, un alta sin enviar o una subida en curso. Los editores no lo usan: sus
// guardas ya guardan o preguntan al salir de la pantalla.
import { onBeforeUnmount, onMounted } from "vue";

const checks = new Set<() => boolean>();

export const hasUnsavedWork = () => [...checks].some((check) => check());

/** Apunta una comprobación; devuelve cómo quitarla. */
export function trackUnsaved(check: () => boolean): () => void {
  checks.add(check);
  return () => checks.delete(check);
}

/** Mientras el componente está montado. */
export function useUnsavedWork(check: () => boolean) {
  onBeforeUnmount(trackUnsaved(check));
}

/**
 * Para un formulario sin borrador: cuenta en cuanto se escribe o se elige algo en la pantalla.
 * Devuelve cómo olvidarlo si, una vez enviado, se sigue en ella.
 */
export function useTypedWork() {
  let typed = false;
  const onInput = () => (typed = true);
  onMounted(() => document.addEventListener("input", onInput));
  onBeforeUnmount(() => document.removeEventListener("input", onInput));
  useUnsavedWork(() => typed);
  return () => {
    typed = false;
  };
}
