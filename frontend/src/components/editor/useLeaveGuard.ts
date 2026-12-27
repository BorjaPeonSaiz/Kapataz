// Salir de un editor con cambios sin guardar: guarda lo pendiente y, si no puede, pregunta en una
// hoja (`LeaveSheet`). Al cerrar o recargar la pestaña pregunta el navegador.
import { onBeforeUnmount, onMounted, type Ref } from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { leaveQuestion } from "./leaveQuestion";

export function useLeaveGuard<S extends string>(options: {
  /** La hoja abierta en el editor: preguntar cierra la que hubiera. */
  sheet: Ref<S | "leave" | null>;
  /** Guarda lo pendiente; devuelve si se puede salir sin preguntar. */
  settled: () => boolean | Promise<boolean>;
  unsaved: () => boolean;
}) {
  const { sheet } = options;
  let leaving = false;

  const question = leaveQuestion(() => {
    sheet.value = "leave";
  });

  function answer(leave: boolean) {
    sheet.value = null;
    question.answer(leave);
  }

  /** Lo que queda en pantalla ya no hay que guardarlo (emitido, borrado o copiado). */
  function release() {
    leaving = true;
  }

  async function canLeave(): Promise<boolean> {
    return leaving || (await options.settled()) || question.ask();
  }
  onBeforeRouteLeave(canLeave);

  function onBeforeUnload(event: BeforeUnloadEvent) {
    if (!leaving && options.unsaved()) event.preventDefault();
  }
  onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
  onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));

  return { answer, release, canLeave };
}
