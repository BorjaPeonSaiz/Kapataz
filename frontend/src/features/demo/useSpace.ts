// Entrar en la demostración y volver a la cuenta propia (docs/08 §6.1, D1). El cambio es de toda
// la sesión; después la pestaña se recarga en el chat, para que no quede en memoria ni en
// sessionStorage nada del otro espacio (CA-FA-07).
import { computed, ref } from "vue";
import { api } from "@/api/client";
import { PROBLEM } from "@/api/problem";
import { call } from "@/api/result";
import { navigation, type Space } from "@/api/space";
import { clearChat } from "@/features/chat/storage";
import { useSessionStore } from "@/stores/session";

export type SpaceProblem = "unavailable" | "failed" | null;

export function useSpace() {
  const session = useSessionStore();
  const switching = ref(false);
  const problem = ref<SpaceProblem>(null);

  const inDemo = computed(() => session.user?.space === "demo");
  const demoAvailable = computed(() => session.user?.demo_available === true);

  async function switchTo(space: Space): Promise<boolean> {
    if (switching.value) return false;
    switching.value = true;
    problem.value = null;
    const r = await call(() => api.PUT("/api/auth/space", { body: { space } }));
    if (!r.ok) {
      switching.value = false;
      if (r.status === 401) session.clear();
      problem.value = r.type === PROBLEM.demoUnavailable ? "unavailable" : "failed";
      return false;
    }
    clearChat();
    try {
      sessionStorage.clear();
    } catch {
      // Sin almacenamiento (modo privado estricto) no hay nada que borrar.
    }
    navigation.reload("/");
    return true;
  }

  return {
    inDemo,
    demoAvailable,
    switching,
    problem,
    enter: () => switchTo("demo"),
    leave: () => switchTo("own"),
  };
}
