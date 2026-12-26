// Salir de un editor con cambios sin guardar: guarda lo pendiente y, si no puede, pregunta en una
// hoja (`LeaveSheet`). Al cerrar o recargar la pestaña pregunta el navegador.
import { onBeforeUnmount, onMounted, type Ref } from "vue";
import { onBeforeRouteLeave } from "vue-router";

export function useLeaveGuard<S extends string>(options: {
  /** La hoja abierta en el editor: preguntar cierra la que hubiera. */
  sheet: Ref<S | "leave" | null>;
  /** Guarda lo pendiente; devuelve si se puede salir sin preguntar. */
  settled: () => boolean | Promise<boolean>;
  unsaved: () => boolean;
}) {
  const { sheet } = options;
  let resolveLeave: ((leave: boolean) => void) | null = null;
  let leaving = false;

  function ask(): Promise<boolean> {
    sheet.value = "leave";
    return new Promise((resolve) => {
      resolveLeave = resolve;
    });
  }

  function answer(leave: boolean) {
    sheet.value = null;
    resolveLeave?.(leave);
    resolveLeave = null;
  }

  /** Lo que queda en pantalla ya no hay que guardarlo (emitido, borrado o copiado). */
  function release() {
    leaving = true;
  }

  async function canLeave(): Promise<boolean> {
    return leaving || (await options.settled()) || ask();
  }
  onBeforeRouteLeave(canLeave);

  function onBeforeUnload(event: BeforeUnloadEvent) {
    if (!leaving && options.unsaved()) event.preventDefault();
  }
  onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
  onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));

  return { answer, release, canLeave };
}
