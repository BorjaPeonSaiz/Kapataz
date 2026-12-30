// La demostración y la cuenta propia (docs/08 §6.1, docs/11 §7): cargar los datos de ejemplo, entrar,
// salir y vaciarlos. El cambio de espacio es de toda la sesión; después la pestaña se recarga en el
// chat, para que no quede en memoria ni en sessionStorage nada del otro espacio (CA-FA-07).
import { computed, ref } from "vue";
import { defineStore, storeToRefs } from "pinia";
import { api } from "@/api/client";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import { call, type ApiFailure } from "@/api/result";
import type { components } from "@/api/schema";
import { navigation, type Space } from "@/api/space";
import { clearChat } from "@/features/chat/storage";
import { useQuotesStore } from "@/stores/quotes";
import { useSessionStore } from "@/stores/session";

export type DemoTrade = components["schemas"]["DemoLoadRequest"]["trade"];

// Uno para toda la app: lo que falla desde «Más» se enseña en la banda (R8-F-10), y no se cambia de
// espacio desde dos sitios a la vez.
const useSpaceState = defineStore("space", () => {
  const switching = ref(false);
  /** Clave de i18n de lo último que ha fallado. */
  const problem = ref<string | null>(null);
  useSessionStore().onClear(() => {
    switching.value = false;
    problem.value = null;
  });
  return { switching, problem };
});

export function useSpace() {
  const session = useSessionStore();
  const account = useQuotesStore();
  const { switching, problem } = storeToRefs(useSpaceState());

  const inDemo = computed(() => session.user?.space === "demo");
  const demoAvailable = computed(() => session.user?.demo_available === true);

  function setDemoAvailable(available: boolean) {
    if (session.user) session.user = { ...session.user, demo_available: available };
  }

  /** Si la pestaña se va a recargar, `switching` se queda puesto: ya no hay nada que pulsar. */
  async function exclusively(run: () => Promise<boolean>): Promise<boolean> {
    if (switching.value) return false;
    switching.value = true;
    problem.value = null;
    const leaving = await run();
    if (!leaving) switching.value = false;
    return leaving;
  }

  function fail(r: ApiFailure, fallback: string): false {
    if (r.status === 401) session.clear();
    else problem.value = r.type ? problemMessageKey(r) : fallback;
    return false;
  }

  function reload(): true {
    clearChat();
    try {
      sessionStorage.clear();
    } catch {
      // Sin almacenamiento (modo privado estricto) no hay nada que borrar.
    }
    navigation.reload("/");
    return true;
  }

  async function goTo(space: Space): Promise<boolean> {
    const r = await call(() => api.PUT("/api/auth/space", { body: { space } }));
    if (r.ok) return reload();
    // Se ha vaciado desde otra pestaña: la hoja pasa a ofrecer la carga.
    if (r.type === PROBLEM.demoUnavailable) setDemoAvailable(false);
    return fail(r, "demo.failed");
  }

  return {
    inDemo,
    demoAvailable,
    switching,
    problem,
    enter: () => exclusively(() => goTo("demo")),
    leave: () => exclusively(() => goTo("own")),
    /** Carga los datos de ejemplo de un oficio y entra. */
    load: (trade: DemoTrade) =>
      exclusively(async () => {
        // Sin suscripción, `observe` lo apunta y los estados vacíos dejan de ofrecerlo (RN-12).
        const r = account.observe(
          await call(() => api.POST("/api/auth/space", { body: { trade } })),
        );
        // Ya los había (otra pestaña, o una respuesta que se perdió): solo queda entrar.
        if (!r.ok && r.type !== PROBLEM.demoAlreadyLoaded) return fail(r, "demo.load.failed");
        setDemoAvailable(true);
        return goTo("demo");
      }),
    /** Borra los datos de ejemplo y vuelve a la cuenta propia. */
    empty: () =>
      exclusively(async () => {
        const r = await call(() => api.DELETE("/api/auth/space"));
        // Ya no los hay: otra pestaña los ha vaciado, y la sesión está en la cuenta propia.
        if (r.ok || r.type === PROBLEM.demoUnavailable) return reload();
        return fail(r, "demo.empty.failed");
      }),
  };
}
