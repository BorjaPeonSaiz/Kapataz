import { ref, watch } from "vue";
import { defineStore } from "pinia";
import { api } from "@/api/client";
import { sessionRejections } from "@/api/session";
import { currentSpace } from "@/api/space";
import type { paths } from "@/api/schema";
import { clearChat } from "@/features/chat/storage";

type Me = paths["/api/auth/me"]["get"]["responses"][200]["content"]["application/json"];

// El servidor no ha confirmado el cierre: la cookie es HttpOnly y sigue valiendo (S10-22). Se apunta
// en el dispositivo, sin datos de nadie, para terminarlo antes de volver a abrir nada.
const LOGOUT_PENDING = "kapataz.logoutPending";
// Marca de un instante: solo sirve para que las demás ventanas reciban el evento `storage`.
const LOGGED_OUT = "kapataz.loggedOut";
// Con mala cobertura una petición puede quedarse colgada minutos, sin fallar.
const WAIT_MS = 8_000;

function readPending(): boolean {
  try {
    return localStorage.getItem(LOGOUT_PENDING) !== null;
  } catch {
    return false;
  }
}

/** Se ha cerrado sesión en otra ventana de este navegador (la app instalada y una pestaña). */
export const isLogoutElsewhere = (event: StorageEvent) =>
  event.key === LOGGED_OUT && event.newValue !== null;

function tellOtherWindows() {
  try {
    localStorage.setItem(LOGGED_OUT, "1");
    localStorage.removeItem(LOGGED_OUT);
  } catch {
    // Sin almacenamiento no hay forma de avisarlas: se enteran con su primer 401.
  }
}

export const useSessionStore = defineStore("session", () => {
  const user = ref<Me | null>(null);
  const loaded = ref(false);
  /** No se ha podido preguntar al servidor quién es: no es lo mismo que no tener sesión. */
  const unreachable = ref(false);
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
        signal: AbortSignal.timeout(WAIT_MS),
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
      clearChat();
      user.value = null;
      unreachable.value = false;
      loaded.value = true;
      return false;
    }
    try {
      const { data, response } = await api.GET("/api/auth/me", {
        signal: AbortSignal.timeout(WAIT_MS),
      });
      user.value = data ?? null;
      // Caducada o cerrada desde otro sitio: la conversación guardada era de esa sesión (S10-49).
      if (response.status === 401) clearChat();
      currentSpace.value = data?.space ?? "own";
      unreachable.value = response.status >= 500;
    } catch {
      user.value = null;
      unreachable.value = true;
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
    unreachable.value = false;
    loaded.value = true;
    // La conversación del chat vive en sessionStorage; se borra aunque el store del chat no
    // se haya creado todavía (p. ej. tras una recarga) y sin esperar a que vuelva el mismo usuario.
    clearChat();
    for (const listener of clearListeners) listener();
  }

  // Caducada, o cerrada desde otro sitio (S7-06). App.vue quita la pantalla y lleva al acceso.
  watch(
    sessionRejections,
    () => {
      if (user.value) clear();
    },
    { flush: "sync" },
  );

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
    tellOtherWindows();
    closing.value = false;
    return revoked;
  }

  return {
    user,
    loaded,
    unreachable,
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
