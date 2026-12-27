import { ref } from "vue";
import { defineStore } from "pinia";
import { api } from "@/api/client";
import { currentSpace } from "@/api/space";
import type { paths } from "@/api/schema";
import { clearChat } from "@/features/chat/storage";

type Me = paths["/api/auth/me"]["get"]["responses"][200]["content"]["application/json"];

// El servidor no ha confirmado el cierre: la cookie es HttpOnly y sigue valiendo (S10-22). Se apunta
// en el dispositivo, sin datos de nadie, para terminarlo antes de volver a abrir nada.
const LOGOUT_PENDING = "kapataz.logoutPending";
const LOGOUT_WAIT_MS = 8_000;

function readPending(): boolean {
  try {
    return localStorage.getItem(LOGOUT_PENDING) !== null;
  } catch {
    return false;
  }
}

export const useSessionStore = defineStore("session", () => {
  const user = ref<Me | null>(null);
  const loaded = ref(false);
  // `leaving`: se ha pedido cerrar sesión y el router va al acceso (router.ts). `closing`: ya no se
  // puede cancelar, se está cerrando.
  const leaving = ref(false);
  const closing = ref(false);
  const logoutPending = ref(readPending());

  function setLogoutPending(pending: boolean) {
    logoutPending.value = pending;
    try {
      if (pending) localStorage.setItem(LOGOUT_PENDING, "1");
      else localStorage.removeItem(LOGOUT_PENDING);
    } catch {
      // Sin almacenamiento, dura lo que la pestaña.
    }
  }

  /** Revoca la sesión en el servidor; falso si no lo ha confirmado. */
  async function revoke(): Promise<boolean> {
    let revoked = false;
    try {
      const { response } = await api.POST("/api/auth/logout", {
        signal: AbortSignal.timeout(LOGOUT_WAIT_MS),
      });
      revoked = response.ok;
    } catch {
      // Sin red, o el servidor no contesta.
    }
    setLogoutPending(!revoked);
    return revoked;
  }

  async function fetchMe(): Promise<boolean> {
    // Quien pulsó «Cerrar sesión» no puede encontrársela abierta al recargar.
    if (readPending() && !(await revoke())) {
      user.value = null;
      loaded.value = true;
      return false;
    }
    try {
      const { data } = await api.GET("/api/auth/me");
      user.value = data ?? null;
      currentSpace.value = data?.space ?? "own";
    } catch {
      user.value = null;
    }
    loaded.value = true;
    return user.value !== null;
  }

  // Cierres de sesión (logout, 401, sesión perdida): otros stores se suscriben aquí para vaciar
  // su estado sin que este store los importe (evita la dependencia circular).
  const clearListeners: Array<() => void> = [];

  function onClear(listener: () => void) {
    clearListeners.push(listener);
  }

  function clear() {
    user.value = null;
    currentSpace.value = "own";
    loaded.value = true;
    // La conversación del chat vive en sessionStorage; se borra aunque el store del chat no
    // se haya creado todavía (p. ej. tras una recarga) y sin esperar a que vuelva el mismo usuario.
    clearChat();
    for (const listener of clearListeners) listener();
  }

  // Lo que hay que terminar mientras la sesión sigue abierta (la voz cancela su transcripción).
  const beforeLogout = new Set<() => Promise<void>>();

  /** Apunta una tarea previa al cierre; devuelve cómo quitarla. */
  function onBeforeLogout(task: () => Promise<void>): () => void {
    beforeLogout.add(task);
    return () => beforeLogout.delete(task);
  }

  /**
   * Cierra la sesión: en este dispositivo, siempre. Falso si el servidor no lo ha confirmado; el
   * acceso lo dice y se vuelve a intentar.
   */
  async function logout(): Promise<boolean> {
    closing.value = true;
    await Promise.allSettled([...beforeLogout].map((task) => task()));
    const revoked = await revoke();
    clear();
    closing.value = false;
    return revoked;
  }

  return {
    user,
    loaded,
    leaving,
    closing,
    logoutPending,
    setLogoutPending,
    revoke,
    fetchMe,
    clear,
    logout,
    onClear,
    onBeforeLogout,
  };
});
