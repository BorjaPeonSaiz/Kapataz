import { ref, watch } from "vue";
import { defineStore } from "pinia";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import { useSessionStore } from "@/stores/session";

/**
 * Estado compartido de presupuestos y catálogo. Hoy solo la marca de solo lectura (RN-12): el
 * servidor no la da de antemano; se aprende al recibir 403 `suscripcion-inactiva` en una
 * escritura, igual que en Documentos, y desde ahí las pantallas ocultan lo que escribe.
 */
export const useQuotesStore = defineStore("quotes", () => {
  const readOnly = ref(false);

  /** Pasa el resultado de una llamada: marca solo lectura o cierra sesión si procede. */
  function observe<T>(result: ApiResult<T>): ApiResult<T> {
    if (result.ok) return result;
    if (result.status === 401) useSessionStore().clear();
    else if (result.type === PROBLEM.subscriptionInactive) readOnly.value = true;
    return result;
  }

  const session = useSessionStore();
  watch(
    () => session.user,
    (user) => {
      if (!user) readOnly.value = false;
    },
  );

  return { readOnly, observe };
});
